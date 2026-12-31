"""A sprint series is one run (L6): the next sprint's plan is checked and frozen in the same run, after the last sprint passed.

Everything goes through ``krun.main``'s operations with real Git and the real modules. Only the sandbox program is a stand-in.
"""
from __future__ import annotations

import os
from argparse import Namespace
from collections.abc import Mapping
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, make_run, plan_text, put_in_state
from krun_testkit import fake_codex, make_deps, plain_git

import krun_checks
import krun_commit
import krun_fingerprint
import krun_hooks
import krun_record
import krun_resume
import krun_start
import krun_sweep
import krun_worktree
from krun_env import OpResult, Question, Refusal
from krun_record import open_run

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

CONFIG = {"mode": "essential", "target": {"baselineGate": "true"}}
FILES = {"a.txt": "a\n", "b.txt": "b\n"}
SECOND = ".planning/specs/sample/sprint-2/PLAN.md"
TWO = {"S2": ["a.txt", "c.txt"]}


class Killed(BaseException):
    """The command was killed at a fault point."""


class Kit:
    """One run on Codex, or on Claude Code without Codex workers, and what its conductor does."""

    def __init__(self, tmp_path: Path, *, host: str = "codex", attended: bool = True, tasks: Mapping | None = None, hooks: Mapping | None = None,
                 state: str = "passed") -> None:
        top = Path(os.path.realpath(tmp_path))
        self.repo, self.host, self.fault = top / "main", host, None
        outside = {name: value for name, value in os.environ.items() if not name.startswith(("CODEX", "CLAUDE"))}  # the session that runs the tests
        environ = {**outside, "PATH": os.pathsep.join([str(top / "bin"), os.environ["PATH"]])}
        self.deps = make_deps(install_root=top / "install", environ=environ, fault=self._fault)
        make_run(top, tasks or {"T1": ["a.txt"]}, host, deps=self.deps, files=FILES, config=CONFIG, attended=attended)
        for name, text in (hooks or {}).items():
            self.write(self.repo / ".git" / "hooks" / name, f"#!/bin/sh\n{text}\n").chmod(0o755)
        fake_codex(top / "bin")

        def begin(run):
            krun_worktree.create_integration(run)
            if host == "codex":
                krun_hooks.save_hooks(run)["states"].update(dict.fromkeys(hooks or {}, state))
            seen = krun_fingerprint.measure_main(run.repo)
            run.record["main"].update(files=seen.files, uncovered=seen.uncovered)
            run.save()
        self.do(begin)
        self.integration = Path(self.record["integration"]["path"])

    def _fault(self, name: str) -> None:
        if name == self.fault:
            self.fault = None
            raise Killed(name)

    @staticmethod
    def write(path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    def do(self, act, **args):
        with open_run(self.repo, RUN_ID, SESSION, write=True, op="test", deps=self.deps) as run:
            return act(run, Namespace(**args)) if args else act(run)

    @property
    def record(self) -> dict:
        with open_run(self.repo, RUN_ID, SESSION, write=False, op="test", deps=self.deps) as run:
            return run.record

    def status(self) -> tuple[dict, list[str]]:
        with open_run(self.repo, RUN_ID, SESSION, write=False, op="test", deps=self.deps) as run:
            seen = krun_resume.snapshot(run)
            return krun_resume.classify(run.record, seen), krun_resume.run_steps(run.record, seen)

    def start(self, task: str, **more) -> OpResult:
        given = {"retry": False, "continue": False, "repair": None, "worker": None, "also_remove_finished": False, **more}
        return self.do(krun_worktree.op_task_start, task=task, **given)

    def build(self, task: str, files: Mapping[str, str], **more) -> dict:
        """One task from its start to the passed integration check. Returns the brief of its worker."""
        brief = self.start(task, **more).data
        for name, text in files.items():
            self.write(Path(brief["path"]) / name, text)
        self.do(krun_worktree.op_task_stopped, task=task, host_confirmed=False)
        self.do(krun_commit.op_task_commit, task=task, file=list(files), message=f"Build {task}")
        self.do(krun_worktree.op_integrate, task=task, also_remove_finished=False)
        assert self.do(krun_checks.op_integration_check, x=None).exit == 0
        return brief

    def judge(self, evaluator: str = "PASS", *unverified: str) -> dict:
        number = self.do(krun_fingerprint.op_fingerprint, role="evaluator", compare=None).data["fingerprint"]
        self.do(krun_checks.op_check, level="evaluation", fingerprint=number, select=None)
        return self.do(krun_checks.op_verdict, fingerprint=number, evaluator=evaluator, unverified=list(unverified) or None).data

    def commit(self, kind: str, files: Mapping[str, str]) -> OpResult:
        for name, text in files.items():
            self.write(self.integration / name, text)
        return self.do(krun_commit.op_commit, kind=kind, file=list(files), from_main=None, message=f"Save the {kind}")

    def plan(self, tasks: Mapping = TWO, path: str = SECOND) -> str:
        text = plan_text(tasks)
        self.write(self.integration / path, text)
        return text

    def start_checks(self, path: str = SECOND, scan: str | None = None) -> OpResult:
        return self.do(krun_start.op_start_checks, plan=path, scan=scan)

    def first_sprint(self) -> None:
        self.build("T1", {"a.txt": "one\n"})
        assert self.judge()["verdict"] == "PASS"
        self.commit("closeout", {f".planning/specs/{RUN_ID}/sprint-1-report.md": "# Sprint 1\n"})


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and set(items) <= set(refusal.items))


@pytest.mark.parametrize("path", [SECOND, PLAN_PATH])
def test_l6_two_sprints_are_built_and_judged_in_one_run(tmp_path, path):
    """The second plan may lie beside the first or replace its file."""
    kit = Kit(tmp_path)
    kit.first_sprint()
    before, text = kit.record["plan"], kit.plan(path=path)
    assert kit.start_checks(path).exit == 0
    assert kit.record["plan"] == before  # until the freeze commit the old plan holds
    commit = kit.commit("freeze", {path: text}).data["commit"]
    after = kit.record
    assert (after["plan"]["path"], after["plan"]["commit"]) == (path, commit) and after["plan"]["sha256"] != before["sha256"]
    assert after["earlierPlans"] == [before] and after["nextPlan"] is None
    brief = kit.build("S2", {"a.txt": "two\n", "c.txt": "c\n"})
    assert (brief["planPath"], brief["planCommit"]) == (path, commit)
    found = kit.judge()
    assert found["verdict"] == "PASS", found["reasons"]
    states, _ = kit.status()
    assert {name: state.state for name, state in states.items()} == {"T1": "merged-and-checked", "S2": "merged-and-checked"}
    footprint = krun_record._read_json(kit.integration / ".kata" / "footprint.json")
    assert {"a.txt", "c.txt"} <= set(footprint["changed"]) and footprint["withinFootprint"]
    done = kit.do(krun_sweep.op_close, incomplete=False)
    assert done.exit == 0, done.data
    assert sorted(plain_git(kit.repo, "show", f"kata/{RUN_ID}/integration:a.txt").split()) == ["two"]


def test_l6_a_sprint_starts_only_from_one_that_has_passed(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": ["a.txt"], "T2": ["b.txt"]})

    def not_yet(*items: str) -> None:
        kit.plan()
        with refused("already-frozen", *items):
            kit.start_checks()
        (kit.integration / SECOND).unlink()
        (kit.integration / SECOND).parent.rmdir()
        assert kit.record["nextPlan"] is None

    not_yet()  # nothing is built
    kit.build("T1", {"a.txt": "one\n"})
    kit.judge()
    not_yet()  # T2 is not built, so the result is NEEDS_WORK
    kit.build("T2", {"b.txt": "two\n"})
    not_yet()  # the verdict is older than the merge
    assert kit.judge("NEEDS_WORK")["verdict"] == "NEEDS_WORK"
    not_yet()
    number = kit.do(krun_fingerprint.op_fingerprint, role="evaluator", compare=None).data["fingerprint"]
    not_yet()  # a newer evaluation is still open
    kit.do(krun_checks.op_check, level="evaluation", fingerprint=number, select=None)
    assert kit.do(krun_checks.op_verdict, fingerprint=number, evaluator="PASS", unverified=None).exit == 0
    kit.plan()
    assert kit.start_checks().exit == 0


def test_l15_the_first_plan_was_written_after_begin_and_does_not_count_as_an_edit_later(tmp_path):
    """The run has taken it over long ago. An edit of that file afterwards is reported like any other."""
    kit = Kit(tmp_path)
    kit.do(lambda run: run.record["main"]["files"].update({PLAN_PATH: "file 0"}) or run.save())  # as ``begin`` saw it
    kit.first_sprint()
    assert not kit.do(krun_fingerprint.compare_main).files
    text = kit.plan()
    kit.start_checks()
    kit.commit("freeze", {SECOND: text})
    assert not kit.do(krun_fingerprint.compare_main).files and not kit.do(krun_fingerprint.compare_inputs).files
    kit.write(kit.repo / PLAN_PATH, "edited\n")
    assert kit.do(krun_fingerprint.compare_main).files == (PLAN_PATH,)


@pytest.mark.parametrize("begun", ["checked", "asked"])
def test_l6_new_work_after_start_checks_makes_the_next_plan_wait_again(tmp_path, begun):
    """The sprint has not passed any more, so its successor is neither frozen nor offered as the next step."""
    kit = Kit(tmp_path)
    kit.first_sprint()
    text = kit.plan()
    kit.start_checks()
    if begun == "asked":
        kit.do(lambda run: run.record["nextPlan"].update(done=False) or run.save())
    note = kit.start("T1", repair="the operator wants more").notes
    assert any(SECOND in one and "start-checks" in one for one in note)
    assert kit.record["nextPlan"] is None
    assert not any("start-checks" in step for step in kit.status()[1])
    before = kit.record["plan"]
    kit.commit("freeze", {SECOND: text})  # it is only a document now
    assert (kit.record["plan"]["path"], kit.record["plan"]["sha256"]) == (before["path"], before["sha256"])


def test_l18_old_mutation_proofs_do_not_stand_for_a_later_merge(tmp_path):
    kit = Kit(tmp_path)
    proofs = kit.write(kit.integration / ".kata" / "mutation.json", '{"records": [], "allNonVacuous": true}')
    kit.build("T1", {"a.txt": "one\n"})
    assert not proofs.exists()


def test_l24_the_next_step_follows_the_last_evaluation(tmp_path):
    """Another session has only this text. It may neither judge a judged run again nor take NEEDS_WORK for a pass."""
    kit = Kit(tmp_path)
    kit.build("T1", {"a.txt": "one\n"})

    def step() -> str:
        [text] = kit.status()[1]
        return text

    assert "Go on with the evaluation" in step()
    kit.judge("NEEDS_WORK")
    assert "NEEDS_WORK" in step() and "--repair" in step() and "closeout" not in step()
    kit.judge("PASS", "AC-3")
    assert "UNVERIFIED" in step() and "AC-3" in step() and "closeout" in step()
    kit.judge()
    for turn in range(2):
        assert "the evaluation passed" in step() and "closeout" in step() and "Go on with the evaluation" not in step()
        kit.commit("closeout", {".planning/HANDOFF.md": f"next {turn}\n"})
    kit.build("T1", {"a.txt": "two\n"}, repair="the evaluator wants more")
    assert "Go on with the evaluation" in step()  # the verdict is older than the merge


@pytest.mark.parametrize("attended", [True, False])
def test_l24_nobody_goes_past_unverified_without_the_operator(tmp_path, attended):
    kit = Kit(tmp_path, attended=attended)
    kit.build("T1", {"a.txt": "one\n"})
    assert kit.judge("PASS", "AC-3")["verdict"] == "UNVERIFIED"
    kit.plan()
    if attended:
        assert any("UNVERIFIED" in note and "AC-3" in note for note in kit.start_checks().notes)
    else:
        with refused("sprint-unverified", "AC-3"):
            kit.start_checks()


def test_l6_a_task_id_is_used_once_in_a_run(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    kit.plan({"t1": ["c.txt"], "S2": ["d.txt"]})
    with refused("task-used", "t1"):
        kit.start_checks()


def test_l6_only_the_checked_plan_is_frozen(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    text = kit.plan()
    before = kit.record
    done = kit.commit("freeze", {SECOND: text})  # only a document so far
    assert kit.record["plan"] == {**before["plan"], "commit": done.data["commit"]} and kit.record["earlierPlans"] == []
    with refused("unknown-task"):
        kit.start("S2")
    other = kit.plan({"S3": ["d.txt"]})
    kit.start_checks()
    changed = other.replace("d.txt", "e.txt")
    kit.commit("freeze", {SECOND: changed})
    assert kit.record["earlierPlans"] == []
    with refused("unknown-task"):
        kit.start("S3")
    kit.commit("freeze", {SECOND: other})
    assert kit.start("S3").data["ownedFiles"] == ["d.txt"]


def test_l6_a_plan_that_is_committed_already_holds_after_its_check(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    text = kit.plan()
    commit = kit.commit("freeze", {SECOND: text}).data["commit"]
    assert kit.start_checks().data["plan"]["commit"] == commit
    assert kit.start("S2").data["planPath"] == SECOND


def test_l6_a_contract_of_an_earlier_sprint_is_not_changed_by_a_freeze(tmp_path):
    kit = Kit(tmp_path)
    kit.commit("freeze", {"contracts/api/__init__.py": "", "contracts/api/api.py": "def price() -> int: ...\n"})
    kit.first_sprint()
    text = kit.plan()
    kit.start_checks()
    with refused("contract-in-use"):
        kit.commit("freeze", {SECOND: text, "contracts/api/api.py": "def price() -> str: ...\n"})


def test_a4_1_a_killed_freeze_of_the_next_plan_is_adopted(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    text = kit.plan()
    kit.start_checks()
    kit.fault = "commit-made"
    with pytest.raises(Killed):
        kit.commit("freeze", {SECOND: text})
    assert kit.record["earlierPlans"] == []
    kit.do(krun_resume.op_resume, operator_confirms=None)
    assert kit.record["plan"]["path"] == SECOND and len(kit.record["earlierPlans"]) == 1 and kit.record["nextPlan"] is None
    assert kit.start("S2").data["planPath"] == SECOND


def test_l6_work_of_an_earlier_sprint_is_repaired_with_its_own_plan(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    first, text = kit.record["plan"], kit.plan({"S2": ["c.txt"]})
    kit.start_checks()
    kit.commit("freeze", {SECOND: text})
    brief = kit.build("T1", {"a.txt": "better\n"}, repair="the evaluator found a mistake")
    assert (brief["planPath"], brief["planCommit"], brief["ownedFiles"]) == (first["path"], first["commit"], ["a.txt"])


def test_l25_a_hook_waived_in_the_first_sprint_is_not_asked_about_again(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"}, state="failed")
    kit.do(krun_record.op_choice, kind="skip-hook", name="pre-commit", scope="run", reason=None, shown=None, answer="skip it")
    kit.first_sprint()
    text = kit.plan()
    assert kit.start_checks().exit == 0
    kit.commit("freeze", {SECOND: text})


def test_l25_the_hooks_are_tested_with_the_next_plan(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": 'if git diff --cached --name-only | grep -q "[.]md$"; then echo no md; exit 1; fi'})
    kit.build("T1", {"a.txt": "one\n"})
    kit.judge()
    text = kit.plan({"S2": ["notes.md"]})
    with pytest.raises(Question, check=lambda question: "pre-commit" in question.items):
        kit.start_checks()
    assert kit.record["nextPlan"]["done"] is False
    kit.do(krun_record.op_choice, kind="skip-hook", name="pre-commit", scope="run", reason=None, shown=None, answer="skip it")
    assert kit.start_checks().exit == 0
    kit.commit("freeze", {SECOND: text})


def test_a4_5_status_leads_from_one_sprint_to_the_next(tmp_path):
    kit = Kit(tmp_path)
    kit.first_sprint()
    assert "krun start-checks --plan" in kit.status()[1][-1] and "next sprint" in kit.status()[1][-1]
    text = kit.plan()
    kit.do(lambda run: (run.record.update(nextPlan={"path": SECOND, "sha256": "0" * 64, "done": False}), run.save()))
    assert f"krun start-checks --plan {SECOND}" in kit.status()[1][0]
    kit.start_checks()
    assert "--kind freeze" in kit.status()[1][0] and SECOND in kit.status()[1][0]
    kit.commit("freeze", {SECOND: text})
    states, steps = kit.status()
    assert states["S2"].next == "Run `krun task-start --task S2`." and not any("freeze" in step for step in steps)


def test_l24_the_verdict_is_kept_in_the_run_record(tmp_path):
    kit = Kit(tmp_path)
    kit.build("T1", {"a.txt": "one\n"})
    said = kit.judge("PASS", "AC-3")
    with open_run(kit.repo, RUN_ID, SESSION, write=False, op="test", deps=kit.deps) as run:
        kept = krun_record.last_verdict(run)
    assert kept == {name: said[name] for name in ("verdict", "reasons", "tested", "unverified", "notRun", "skippedTests", "report")}


def test_l6_claude_code_commits_the_next_plan_with_git(tmp_path, monkeypatch):
    kit = Kit(tmp_path, host="claude")
    kit.do(lambda run: (put_in_state(run, "T1", "merged-and-checked"), run.save()))
    said = {"verdict": "PASS", "tested": kit.record["integration"]["commit"], "unverified": []}
    monkeypatch.setattr(krun_record, "last_verdict", lambda run: said)
    kit.plan()
    kit.start_checks()
    assert "record-commit --kind freeze" in kit.status()[1][0]
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "-m", f"Sprint 2\n\nKata-Run: {RUN_ID}\nKata-Kind: freeze")
    commit = plain_git(kit.integration, "rev-parse", "HEAD")
    kit.do(krun_commit.op_record_commit, kind="freeze", commit=commit, task=None)
    assert kit.record["plan"]["commit"] == commit and kit.record["earlierPlans"][0]["path"] == PLAN_PATH
