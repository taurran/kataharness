"""Tests for the operations of krun_record: question, answer, choice and save (plan task T6, DESIGN L2, L24, L27, L32)."""
from __future__ import annotations

import json
import os
import sys
from argparse import Namespace
from types import ModuleType

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, attempt, make_run, put_in_state
from krun_testkit import NOW, make_deps

import krun_record
from krun_env import Refusal
from krun_record import BadMove, move, open_run, require_open_for_work

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

ADDS, ROW = "tests/test_a.py::test_adds", "tests/test_a.py::test_rows[1-2]"
OTHER_ROW, LATER = "tests/test_a.py::test_rows[3-4]", "tests/test_b.py::test_later"
TASKS = {"T1": {"ownership": ["a.txt"], "fixes_tests": [ADDS, ROW]}, "T2": {"ownership": ["b.txt"], "depends_on": ["T1"]}}
START = {"result": 1, "failed": [ADDS, ROW, OTHER_ROW, LATER], "done": False}
SHOWN = "d" * 64


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and refusal.exit == 2 and set(items) <= set(refusal.items))


def question(run, scope="task", task="T1", text="Which one?", option=None):
    return krun_record.op_question(run, Namespace(scope=scope, task=task, text=text, option=option)).data


def answer(run, number, text="The first."):
    return krun_record.op_answer(run, Namespace(id=number, answer=text)).data


def choose(run, kind="skip-test", name=ADDS, scope=None, reason=None, shown=None, answer="Skip it."):
    args = Namespace(kind=kind, name=name, scope=scope, reason=reason, shown=shown, answer=answer)
    before = json.dumps(run.record, sort_keys=True)
    try:
        return krun_record.op_choice(run, args).data["choice"]
    except Refusal:
        assert json.dumps(run.record, sort_keys=True) == before
        raise


@pytest.fixture
def run(tmp_path):
    """A run during its starting check, with failed tests."""
    return make_run(tmp_path, TASKS, startingCheck=START).run


@pytest.fixture
def working(tmp_path):
    """An attended run whose T1 has started."""
    run = make_run(tmp_path, TASKS, startingCheck={"failed": [ADDS]}).run
    put_in_state(run, "T1", "running")
    return run


# --------------------------------------------------------------------------- #
# Questions and answers (L2)
# --------------------------------------------------------------------------- #


def test_a5_1_an_open_run_question_holds_an_attended_run(run):
    require_open_for_work(run)
    data = question(run, "run", None, option=["Yes", "No"])
    assert data["question"] == {"id": 1, "scope": "run", "task": None, "text": "Which one?", "options": ["Yes", "No"], "answer": None}
    second = question(run, "run", None)["question"]["id"]
    with refused("question-open", "1", "2"):
        require_open_for_work(run)
    answer(run, 1)
    with refused("question-open", "2"):
        require_open_for_work(run)
    answer(run, second)
    require_open_for_work(run)


def test_l2_an_unattended_run_goes_on(tmp_path):
    run = make_run(tmp_path, attended=False).run
    question(run, "run", None)
    require_open_for_work(run)


def test_l2_a_task_question_parks_that_task_only(run):
    put_in_state(run, "T1", "running")
    data = question(run)
    assert data["parked"] == "T1" and krun_record.task_state(run, "T1") == "parked"
    require_open_for_work(run)
    with pytest.raises(BadMove):  # one question at a time for a task
        question(run)
    assert len(run.record["questions"]) == 1
    assert krun_record.task_state(run, "T2") == "not-started"
    data = answer(run, 1)
    assert (data["task"], data["state"]) == ("T1", "running") and krun_record.task_state(run, "T1") == "running"
    assert run.record["questions"][0]["answer"] == "The first."


def test_l2_a_task_can_be_parked_before_it_starts(run):
    assert question(run, task="T2")["parked"] == "T2"
    with pytest.raises(BadMove):
        move(run, "T2", "running", attempt=attempt(run, "T2"))
    assert answer(run, 1)["state"] == "not-started"
    move(run, "T2", "running", attempt=attempt(run, "T2"))


def test_l2_a_question_that_cannot_be_recorded(run):
    for bad in ({"scope": "run"}, {"scope": "task", "task": None}, {"scope": "all"}, {"text": " "}, {"text": None}):
        with refused("bad-question"):
            question(run, **bad)
    with refused("unknown-task", "T9"):
        question(run, task="T9")
    put_in_state(run, "T1", "merged-and-checked")
    with pytest.raises(BadMove):
        question(run)
    assert run.record["questions"] == []


def test_l2_an_answer_is_given_once_and_in_words(run):
    question(run)
    for empty in ("", "  \n", None):
        with refused("no-answer"):
            answer(run, 1, empty)
    assert krun_record.task_state(run, "T1") == "parked"
    with refused("no-question"):
        answer(run, 7)
    answer(run, 1, " as typed ")
    assert run.record["questions"][0]["answer"] == " as typed "
    with refused("already-answered"):
        answer(run, 1, "another")


def test_l2_a_late_answer_does_not_move_a_task_that_went_on(run):
    question(run)
    run.record["questions"][0]["answer"] = "x"
    move(run, "T1", "not-started")
    run.record["questions"][0]["answer"] = None
    assert answer(run, 1)["state"] is None
    question(run)
    run.record["questions"].append({"id": 9, "scope": "task", "task": "T1", "text": "?", "options": [], "answer": None})
    assert answer(run, 9)["state"] is None  # the task was parked by question 2
    assert krun_record.task_state(run, "T1") == "parked"


def test_l2_the_question_is_kept_when_the_call_ends(tmp_path):
    repo, _, _ = make_run(tmp_path)
    with open_run(repo, RUN_ID, SESSION, write=True, op="question", deps=make_deps()) as run:
        question(run)
    with open_run(repo, RUN_ID, SESSION, write=False) as run:
        assert run.record["tasks"]["T1"] == {"state": "parked", "parkedFrom": "not-started", "question": 1, "attempts": []}


# --------------------------------------------------------------------------- #
# Skipping a test (L24)
# --------------------------------------------------------------------------- #


def test_l24_a_test_that_failed_at_the_start_can_be_skipped(run):
    assert choose(run) == {
        "kind": "skip-test", "name": ADDS, "scope": "run", "reason": "start", "shown": None, "answer": "Skip it.", "at": NOW.isoformat(),
    }
    choose(run, name=ROW, scope="run", reason="start")
    assert [choice["name"] for choice in run.record["choices"]] == [ADDS, ROW]


def test_l24_only_a_named_failing_test(run):
    for name in ("tests/test_a.py::test_other", "tests/test_a.py", "tests/test_a.py::test_add", "", None, f"{ADDS},{LATER}"):
        with refused("not-a-failed-test"):
            choose(run, name=name)
    with refused("parametrized-test", ROW, OTHER_ROW):
        choose(run, name="tests/test_a.py::test_rows")
    choose(run)
    with refused("already-chosen"):
        choose(run)


@pytest.mark.parametrize("bad, code", [
    ({"answer": ""}, "no-answer"), ({"answer": " "}, "no-answer"), ({"kind": "skip"}, "bad-choice"), ({"scope": "commit:T1#1"}, "bad-scope"),
    ({"reason": "because"}, "bad-reason"), ({"kind": "expect-fix", "reason": "start"}, "bad-choice"),
])
def test_a3_17_a_choice_needs_an_answer_and_the_right_form(run, bad, code):
    with refused(code):
        choose(run, **bad)


def test_a_b7_a_later_skip_needs_a_stored_failure_and_a_reason(working):
    run = working
    for reason in (None, "start"):  # although it failed at the start
        with refused("reason-needed"):
            choose(run, reason=reason)
    for reason in ("fix-limit", "sandbox-refused"):
        with refused("not-a-failed-test"):
            choose(run, name=LATER, reason=reason)
    krun_record.add_result(run, {"tests": {LATER: "failed", ADDS: "passed", ROW: "failed"}}, "")
    krun_record.add_result(run, {"hook": "pre-commit"}, "")  # a hook's result has no tests
    krun_record.add_result(run, {"tests": {LATER: "passed"}}, "")
    with refused("not-a-failed-test"):
        choose(run, reason="fix-limit")
    with refused("parametrized-test", ROW):
        choose(run, name="tests/test_a.py::test_rows", reason="fix-limit")
    assert choose(run, name=LATER, reason="fix-limit")["reason"] == "fix-limit"
    assert choose(run, name=ROW, reason="sandbox-refused")["reason"] == "sandbox-refused"


def test_a_b7_no_later_skip_when_unattended(tmp_path):
    run = make_run(tmp_path, TASKS, attended=False).run
    krun_record.add_result(run, {"tests": {LATER: "failed"}}, "")
    with refused("unattended"):  # also before the first task-start
        choose(run, name=LATER, reason="fix-limit")
    put_in_state(run, "T1", "running")
    with refused("unattended"):
        choose(run, name=LATER, reason="fix-limit")


def test_a3_17_nothing_new_after_unattended_work_started(tmp_path):
    run = make_run(tmp_path, TASKS, attended=False, startingCheck=START, hooksAtStart={"states": {"pre-commit": "failed"}}).run
    choose(run)  # the operator can still answer questions of the start
    put_in_state(run, "T1", "running")
    for kind, name in (("skip-test", LATER), ("expect-fix", ROW), ("skip-hook", "pre-commit"), ("unsigned", None)):
        with refused("unattended"):
            choose(run, kind=kind, name=name, scope="run")
    put_in_state(run, "T2", "running")
    run.record["tasks"]["T1"]["attempts"][-1]["stop"] = "confirmed"
    move(run, "T1", "not-started")
    with refused("unattended"):
        choose(run, name=LATER)


def test_l24_the_plan_must_be_the_checked_one(run):
    (run.repo / PLAN_PATH).write_text("changed", encoding="utf-8")  # the live file is not read
    choose(run)
    (run.dir / "inputs" / "PLAN.md").write_text("---\nstatus: frozen\nownership: {T1: [a]}\nverify: {T1: [{command: x}]}\n---\n", encoding="utf-8")
    for kind in ("skip-test", "expect-fix"):
        with refused("plan-changed"):
            choose(run, kind=kind, name=ROW)


# --------------------------------------------------------------------------- #
# Expected to fix (L24, EV-1)
# --------------------------------------------------------------------------- #


def test_l24_expect_fix(run):
    assert choose(run, kind="expect-fix")["kind"] == "expect-fix"
    choose(run, kind="expect-fix", name=ROW)
    with refused("parametrized-test"):
        choose(run, kind="expect-fix", name="tests/test_a.py::test_rows")
    with refused("no-fixing-task", LATER):
        choose(run, kind="expect-fix", name=LATER)
    with refused("not-a-failed-test"):
        choose(run, kind="expect-fix", name="tests/test_a.py::test_other")


def test_l24_expect_fix_only_during_the_starting_check(run):
    run.record["startingCheck"]["done"] = True
    with refused("start-only"):
        choose(run, kind="expect-fix")


def test_l24_expect_fix_only_when_codex_conducts(tmp_path):
    run = make_run(tmp_path, TASKS, host="claude", startingCheck=START).run
    with refused("codex-only"):
        choose(run, kind="expect-fix")


def test_l24_expect_fix_wants_the_checked_plan(run):
    plan = krun_record.saved_plan(run)
    run.record["plan"]["sha256"] = "0" * 64
    for given in (plan, None):
        with refused("plan-changed"):
            krun_record.record_choice(run, given, kind="expect-fix", name=ADDS, scope="run", answer="Fix it.")


def test_l24_a_later_skip_of_an_expected_test_keeps_both(run):
    choose(run, kind="expect-fix")
    run.record["startingCheck"]["done"] = True
    put_in_state(run, "T1", "running")
    krun_record.add_result(run, {"tests": {ADDS: "failed"}}, "")
    choose(run, reason="fix-limit")
    assert [(choice["kind"], choice["name"]) for choice in run.record["choices"]] == [("expect-fix", ADDS), ("skip-test", ADDS)]


def test_l24_a_skipped_test_is_not_expected_to_fix(run):
    choose(run)
    with refused("already-chosen"):
        choose(run, kind="expect-fix")


# --------------------------------------------------------------------------- #
# Waivers and signing (L25, L27)
# --------------------------------------------------------------------------- #

HOOKS = {"states": {"pre-commit": "failed", "commit-msg": "not tested", "prepare-commit-msg": "passed", "other": "waived"}}


def test_a3_17_one_waiver_covers_one_hook(run):
    run.record["hooksAtStart"] = HOOKS
    waive = {"kind": "skip-hook", "scope": "run"}
    assert choose(run, name="pre-commit", **waive)["scope"] == "run"
    for name in ("pre-commit,commit-msg", "pre-commit commit-msg", "all", "", None):
        with refused("unknown-hook"):
            choose(run, name=name, **waive)
    for name in ("prepare-commit-msg", "other"):
        with refused("hook-not-failed"):
            choose(run, name=name, **waive)
    with refused("already-chosen"):
        choose(run, name="pre-commit", **waive)
    choose(run, name="commit-msg", **waive)
    assert [choice["name"] for choice in run.record["choices"]] == ["pre-commit", "commit-msg"]


def test_l27_a_waiver_for_one_commit(working):
    run = working
    run.record["hooksAtStart"] = HOOKS
    for scope in (None, "", "commit:T1", "commit:T1#2", "commit:T2#1", "commit:T1#1 ", "commit:T1#1,commit:T2#1", "task"):
        with refused("bad-scope"):
            choose(run, kind="skip-hook", name="prepare-commit-msg", scope=scope)
    choose(run, kind="skip-hook", name="prepare-commit-msg", scope="commit:T1#1")
    with refused("already-chosen"):
        choose(run, kind="skip-hook", name="prepare-commit-msg", scope="commit:T1#1")
    move(run, "T1", "unverified")
    run.record["tasks"]["T1"]["attempts"][-1]["stop"] = "confirmed"
    move(run, "T1", "running", attempt=attempt(run))
    with refused("bad-scope"):
        choose(run, kind="skip-hook", name="commit-msg", scope="commit:T1#1")
    choose(run, kind="skip-hook", name="prepare-commit-msg", scope="commit:T1#2")


def test_l27_no_hooks_no_waiver(run):
    with refused("unknown-hook"):
        choose(run, kind="skip-hook", name="pre-commit", scope="run")


def test_l25_unsigned_commits_are_chosen_at_the_start(run):
    assert choose(run, kind="unsigned", name=None)["scope"] == "run"
    with refused("already-chosen"):
        choose(run, kind="unsigned", name=None)
    run.record["choices"].clear()
    run.record["startingCheck"]["done"] = True
    with refused("start-only"):
        choose(run, kind="unsigned", name=None)


# --------------------------------------------------------------------------- #
# Accepting a difference (L15, L18)
# --------------------------------------------------------------------------- #


@pytest.fixture
def fingerprints(monkeypatch):
    """A stand-in for ``krun_fingerprint``, which a later task builds. It refuses what was not shown."""
    module, calls = ModuleType("krun_fingerprint"), []

    def accept(name):
        def accept_it(run, shown):
            calls.append((name, shown))
            if shown != SHOWN:
                raise Refusal("difference-changed", "the difference is now another", (SHOWN,))
        return accept_it
    module.accept_inputs, module.accept_main = accept("inputs"), accept("main")
    monkeypatch.setitem(sys.modules, "krun_fingerprint", module)
    return calls


@pytest.mark.parametrize("kind, called", [("accept-inputs", "inputs"), ("accept-main-change", "main")])
def test_l18_accepting_is_bound_to_what_was_shown(tmp_path, fingerprints, kind, called):
    run = make_run(tmp_path, attended=False).run  # an unattended run waits for this answer
    put_in_state(run, "T1", "running")
    for shown in (None, "0" * 64):
        with refused("difference-changed", SHOWN):
            choose(run, kind=kind, name=None, shown=shown)
    with refused("no-answer"):
        choose(run, kind=kind, name=None, shown=SHOWN, answer="")
    assert fingerprints == [(called, None), (called, "0" * 64)]
    for _ in range(2):  # the project may change again
        assert choose(run, kind=kind, name=None, shown=SHOWN)["shown"] == SHOWN
    assert [call[0] for call in fingerprints] == [called] * 4 and len(run.record["choices"]) == 2


def test_l18_a_choice_is_never_recorded_without_the_hash(run):
    for kind in ("accept-inputs", "accept-main-change"):
        with refused("not-shown"):
            krun_record.record_choice(run, None, kind=kind, name=None, scope=None, answer="Yes.")
    krun_record.record_choice(run, None, kind="accept-inputs", name=None, scope=None, answer="Yes.", shown=SHOWN)
    assert len(run.record["choices"]) == 1


# --------------------------------------------------------------------------- #
# Saving files (L32, L33)
# --------------------------------------------------------------------------- #


def save(run, name, source):
    return krun_record.op_save(run, Namespace(name=name, **{"from": source})).data


def test_l32_save_copies_a_named_file(tmp_path):
    run = make_run(tmp_path, worktree=True).run
    tree = run.record["integration"]["path"]
    for folder in (run.repo / ".kata", tree):
        with open(os.path.join(folder, "one.json"), "wb") as file:
            file.write(b"\xff" + os.fsencode(folder))
    assert save(run, "RESULT.json", ".kata/one.json") == {"saved": "RESULT.json", "files": [".kata/one.json"]}
    assert (run.dir / "RESULT.json").read_bytes() == b"\xff" + os.fsencode(run.repo / ".kata")
    save(run, "RESULT.json", os.path.join(tree, "one.json"))  # an absolute path, and an earlier copy is replaced
    assert (run.dir / "RESULT.json").read_bytes() == b"\xff" + os.fsencode(tree)


def test_l32_save_takes_only_the_five_names_from_the_project(tmp_path):
    run = make_run(tmp_path, files={"x.json": "{}"}).run
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    for name in ("record.json", "../x", "understand.html", None):
        with refused("bad-name"):
            save(run, name, "x.json")
    with refused("outside-project"):
        save(run, "RESULT.json", str(outside))
    with refused("outside-project"):
        save(run, "RESULT.json", f"{run.repo}/../outside.json")
    with refused("bad-path"):
        save(run, "RESULT.json", "../outside.json")
    with refused("file-missing"):
        save(run, "RESULT.json", "missing.json")
    assert not (run.dir / "RESULT.json").exists()
    for name in ("RESULT.json", "understand.md", "closeout.html", "concurrency.json", "telemetry-row.json"):
        save(run, name, "x.json")
        assert (run.dir / name).exists()


@posix_only
def test_l33_save_follows_no_link(tmp_path):
    run = make_run(tmp_path, worktree=True).run
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "f").write_text("secret", encoding="utf-8")
    tree = run.record["integration"]["path"]
    os.symlink(secret / "f", os.path.join(tree, "f"))
    os.symlink(secret, run.repo / "folder")
    for source in (os.path.join(tree, "f"), "folder/f"):
        with refused("link-in-path"):
            save(run, "RESULT.json", source)
    assert not (run.dir / "RESULT.json").exists()
