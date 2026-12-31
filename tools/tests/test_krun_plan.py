"""Tests for krun_plan, against the real Git (plan task T6, DESIGN L8)."""
from __future__ import annotations

import hashlib

import pytest
from krun_runkit import PLAN_PATH, plan_text
from krun_testkit import make_repo, plain_git

import krun_plan
from krun_env import Refusal

HASH = "a" * 64


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and set(items) <= set(refusal.items))


def parse(body: str, **kwargs):
    return krun_plan.parse_plan(f"---\nstatus: FROZEN\n{body}\n---\n", "PLAN.md", **kwargs)


def test_l8_every_field_is_read():
    plan = parse(f"""
ownership: {{T2: ["web/", "./b.txt"], T1: [a.txt]}}
waves: {{w1: [T1], w2: [T2]}}
depends_on: {{T2: [T1]}}
builds_against: {{T2: ["C1@{HASH}"]}}
verify: {{T1: [{{runner: web, args: ["web/a.test.ts"]}}, {{runner: api}}, {{command: "pytest -q"}}]}}
build_outputs: {{T2: ["web/dist/"]}}
fixes_tests: {{T1: ["web/a.test.ts::cart > adds an item"]}}
installs: [T2]""", commit="c")
    assert plan.tasks == ("T2", "T1")  # plan order
    assert plan.ownership == {"T2": ["web/", "b.txt"], "T1": ["a.txt"]}
    assert plan.depends_on == {"T2": ["T1"], "T1": []}
    assert plan.builds_against == {"T2": [f"C1@{HASH}"], "T1": []}
    assert plan.verify == {
        "T1": [{"runner": "web", "args": ["web/a.test.ts"]}, {"runner": "api", "args": []}, {"command": "pytest -q"}], "T2": [],
    }
    assert plan.build_outputs == {"T2": ["web/dist/"], "T1": []}
    assert plan.fixes_tests == {"T1": ["web/a.test.ts::cart > adds an item"], "T2": []}
    assert plan.installs == frozenset({"T2"})
    assert (plan.path, plan.commit) == ("PLAN.md", "c")


def test_l8_only_ownership_is_required():
    plan = parse("ownership: {T1: []}")
    assert plan.tasks == ("T1",) and plan.verify == {"T1": []} and plan.installs == frozenset()


def test_l8_the_hash_is_that_of_the_file():
    text = "---\nstatus: frozen (a note)\nownership: {T1: [a]}\n---\nodd byte: \udcff\n"
    plan = krun_plan.parse_plan(text, "PLAN.md")
    assert plan.sha256 == hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
    # Git can commit a file with other line endings than it has on disk, as it does on Windows (AM-92)
    windows = krun_plan.parse_plan(text.replace("\n", "\r\n"), "PLAN.md")
    assert windows.sha256 == plan.sha256 and windows.tasks == plan.tasks == ("T1",)


def test_am_92_a_byte_order_mark_hides_no_front_matter():
    assert krun_plan.parse_plan("\ufeff---\r\nstatus: FROZEN\r\nownership: {T1: [a]}\r\n---\r\n", "PLAN.md").tasks == ("T1",)


@pytest.mark.parametrize("status", ["DRAFT", "", "not frozen"])
def test_l8_only_a_frozen_plan(status):
    with refused("plan-not-frozen"):
        krun_plan.parse_plan(plan_text(status=status), "PLAN.md")


@pytest.mark.parametrize("text", [
    "no front matter", "---\nstatus: frozen\n", "---\n- a\n---\n", "---\n: : :\n---\n",
    "---\nstatus: frozen\nownership: !!python/object/apply:os.getcwd []\n---\n",
])
def test_l8_unreadable_front_matter_is_refused(text):
    with refused("plan-invalid"):
        krun_plan.parse_plan(text, "PLAN.md")


@pytest.mark.parametrize("line", [
    "depends_on: {T1: [T9]}", "depends_on: {T9: [T1]}", "waves: {w1: [T1, T9]}", "verify: {T9: []}",
    "build_outputs: {T9: [d]}", "fixes_tests: {T9: [t]}", "installs: [T9]", f"builds_against: {{T9: ['C@{HASH}']}}",
])
def test_l8_an_unknown_task_name_is_refused(line):
    with refused("plan-invalid", "T9"):
        parse(f"ownership: {{T1: [a]}}\n{line}")


@pytest.mark.parametrize("entry", [
    "{}", "{runner: web, command: x}", "{runner: web, arg: [a]}", "{command: x, args: [a]}", "{command: ''}",
    "{command: [a, b]}", "{runner: 3}", "{runner: web, args: a}", "{runner: web, args: [1]}", "text",
])
def test_l8_a_verify_entry_names_a_runner_or_a_command(entry):
    with refused("plan-invalid"):
        parse(f"ownership: {{T1: [a]}}\nverify: {{T1: [{entry}]}}")


@pytest.mark.parametrize("one, other", [
    ("a.txt", "a.txt"), ("src/", "src/a.py"), ("src/a.py", "src"), ("src", "src/"), ("Src/a.py", "src/A.py"), ("./a", "a"),
])
def test_l8_overlapping_ownership_is_refused(one, other):
    with refused("plan-invalid"):
        parse(f"ownership: {{T1: ['{one}'], T2: ['{other}']}}")


def test_l8_a_common_beginning_is_no_overlap():
    assert parse("ownership: {T1: [src/a, src/a/b], T2: [src/ab, src/a.py]}").tasks == ("T1", "T2")


@pytest.mark.parametrize("path", ["/a", "../a", "a/../b", ".", "a\\b", "C:/a", "src/**", ""])
def test_l8_a_path_lies_below_the_project(path):
    for line in (f"ownership: {{T1: ['{path}']}}", f"ownership: {{T1: [a]}}\nbuild_outputs: {{T1: ['{path}']}}"):
        with refused("plan-invalid"):
            parse(line)


@pytest.mark.parametrize("body", [
    "ownership: {}", "ownership: [a]", "ownership: {T1: a}", "ownership: {T1: [a], T1: [b]}", "ownership: {T1: [a], t1: [b]}",
    "ownership: {T1: [a]}\ndepends_on: {T1: [T1]}",
    "ownership: {T1: [a], T2: [b], T3: [c]}\ndepends_on: {T1: [T2], T2: [T1]}",
    "ownership: {T1: [a]}\ndepends_on: [T1]", "ownership: {T1: [a]}\nverify: {T1: x}", "ownership: {T1: [a]}\nverify: {T1: {}}",
    "ownership: {T1: [a]}\nfixes_tests: {T1: [' ']}", "ownership: {T1: [a]}\nwaves: [T1]",
    "ownership: {T1: [a]}\nbuilds_against: {T1: [C1]}",
    "ownership: {T1: [a], T2: [b]}\nfixes_tests: {T1: [t], T2: [t]}",
])
def test_l8_a_plan_in_doubt_is_refused(body):
    with refused("plan-invalid"):
        parse(body)


@pytest.mark.parametrize("name", [
    "integration", "Integration", "T1-attempt2", "a/b", "a..b", "-a", "a.lock", "a.", "", "1", "a b", "a" * 65,
])
def test_l10_a_task_name_fits_a_branch_and_a_folder(name):
    assert krun_plan.is_task_id(name) is (name == "1")
    with refused("plan-invalid"):
        parse(f"ownership: {{{name or repr('')}: [a]}}")  # an unquoted 1 is a number


def test_l8_verify_is_required_when_codex_builds():
    body = "ownership: {T1: [a], T2: [b]}\nverify: {T1: [{command: x}]}"
    assert parse(body).verify["T2"] == []
    with refused("plan-invalid", "T2"):
        parse(body, codex_builds=True)


def test_l8_load_plan_reads_the_commit_and_not_the_file(tmp_path):
    repo = make_repo(tmp_path, files={PLAN_PATH: plan_text()})
    commit = plain_git(repo, "rev-parse", "HEAD")
    tree = repo / ".kata" / "tree"
    plain_git(repo, "worktree", "add", "-q", "-b", "task", str(tree))
    before = krun_plan.load_plan(repo, commit, PLAN_PATH)
    for folder in (repo, tree):  # a worker weakens its own check
        (folder / PLAN_PATH).write_text(plan_text({"T1": {"ownership": ["a.txt"], "verify": [{"command": "echo"}]}}))
    plain_git(tree, "commit", "-qam", "changed")
    assert krun_plan.load_plan(repo, commit, PLAN_PATH) == before
    assert before.verify["T1"] == [{"command": "true"}] and before.commit == commit
    assert before.sha256 == hashlib.sha256(plan_text().encode()).hexdigest()


def test_l8_load_plan_refuses_a_branch_and_a_missing_plan(tmp_path):
    repo = make_repo(tmp_path, files={PLAN_PATH: plan_text({"T1": {"ownership": ["a"], "verify": []}})})
    commit = plain_git(repo, "rev-parse", "HEAD")
    for name in ("main", commit[:12], None):
        with refused("bad-commit"):
            krun_plan.load_plan(repo, name, PLAN_PATH)
    with refused("plan-missing"):
        krun_plan.load_plan(repo, commit, "other.md")
    with refused("plan-invalid", "T1"):
        krun_plan.load_plan(repo, commit, PLAN_PATH, codex_builds=True)
