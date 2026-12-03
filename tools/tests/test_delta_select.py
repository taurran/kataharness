"""Tests for tools/delta_select.py — delta-gate check selection.

Every test builds a REAL throwaway git repo under ``tmp_path`` (no mocks of git):
the selection is only trustworthy if it is right about what git actually reports.

Coverage:
- unchanged target ⇒ carried, with base/head/diff evidence
- changed target ⇒ rerun; glob and extra-input matching
- new check (absent from the previous record) ⇒ rerun
- a changed global input (lockfile/toolchain) ⇒ everything rerun
- solo (load-sensitive) flag passes through
- production_changed: test-only change ⇒ False (full-suite result carries);
  production change ⇒ True
- fail-closed: unknown base, unknown head, option-shaped ref, malformed spec,
  absolute / ``..`` target, duplicate id, non-repo path ⇒ everything rerun
- CLI --json emits the same selection
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import delta_select


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def _commit(repo: Path, files: dict[str, str], msg: str) -> str:
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    _git(r, "config", "commit.gpgsign", "false")
    _commit(r, {
        "src/a.rs": "fn a() {}\n",
        "src/b.rs": "fn b() {}\n",
        "tests/t_a.rs": "#[test] fn ta() {}\n",
        "Cargo.lock": "v1\n",
        "README.md": "readme\n",
    }, "base")
    return r


def _ids(entries: list[dict]) -> list[str]:
    return [e["id"] for e in entries]


SPECS = [
    {"id": "mut-a", "targets": ["src/a.rs"]},
    {"id": "mut-b", "targets": ["src/b.rs"]},
]


def test_unchanged_target_is_carried_with_evidence(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"src/a.rs": "fn a() { 1; }\n"}, "touch a")

    sel = delta_select.select(str(repo), base, head, SPECS)

    assert _ids(sel["rerun"]) == ["mut-a"]
    assert sel["rerun"][0]["reason"] == "input-changed"
    assert sel["rerun"][0]["matched"] == ["src/a.rs"]
    assert _ids(sel["carry"]) == ["mut-b"]
    ev = sel["carry"][0]["evidence"]
    assert ev["base"] == base and ev["head"] == head
    assert ev["changed_files"] == ["src/a.rs"]
    assert ev["inputs"] == ["src/b.rs"]
    assert ev["matched"] == []
    assert sel["error"] is None


def test_glob_and_extra_inputs_trigger_rerun(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"tests/t_a.rs": "#[test] fn ta() { assert!(true); }\n"}, "test edit")
    specs = [
        {"id": "mut-a", "targets": ["src/a.rs"], "inputs": ["tests/*.rs"]},
        {"id": "mut-b", "targets": ["src/b.rs"]},
        {"id": "dir", "targets": ["tests/"]},
    ]

    sel = delta_select.select(str(repo), base, head, specs)

    assert _ids(sel["rerun"]) == ["mut-a", "dir"]
    assert _ids(sel["carry"]) == ["mut-b"]


def test_new_check_is_rerun_even_if_inputs_unchanged(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"README.md": "changed\n"}, "docs")

    sel = delta_select.select(str(repo), base, head, SPECS, previous_ids=["mut-b"])

    assert sel["rerun"] == [{"id": "mut-a", "reason": "new-check", "matched": [], "solo": False}]
    assert _ids(sel["carry"]) == ["mut-b"]


def test_global_input_change_reruns_everything(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"Cargo.lock": "v2\n"}, "deps")

    sel = delta_select.select(str(repo), base, head, SPECS, global_inputs=["Cargo.lock"])

    assert _ids(sel["rerun"]) == ["mut-a", "mut-b"]
    assert {e["reason"] for e in sel["rerun"]} == {"global-input-changed"}
    assert sel["carry"] == []


def test_solo_flag_passes_through(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"src/a.rs": "x\n", "src/b.rs": "y\n"}, "both")
    specs = [{"id": "live", "targets": ["src/a.rs"], "solo": True}, SPECS[1]]

    sel = delta_select.select(str(repo), base, head, specs)

    assert [(e["id"], e["solo"]) for e in sel["rerun"]] == [("live", True), ("mut-b", False)]


def test_production_changed_false_for_test_and_doc_only(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"tests/t_a.rs": "changed\n", "README.md": "x\n"}, "tests+docs")

    assert delta_select.production_changed(base, head, ["tests/*", "*.md"], repo=str(repo)) is False


def test_production_changed_true_for_source_change(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"tests/t_a.rs": "changed\n", "src/b.rs": "x\n"}, "src")

    assert delta_select.production_changed(base, head, ["tests/*", "*.md"], repo=str(repo)) is True


def test_production_changed_fails_closed_on_unknown_base(repo: Path) -> None:
    assert delta_select.production_changed("0" * 40, "HEAD", ["tests/*"], repo=str(repo)) is True


@pytest.mark.parametrize("base,head", [
    ("0" * 40, "HEAD"),          # unknown base
    ("HEAD", "no-such-ref"),     # unknown head
    ("--output=x", "HEAD"),      # option-shaped ref
])
def test_bad_refs_fail_closed(repo: Path, base: str, head: str) -> None:
    sel = delta_select.select(str(repo), base, head, SPECS)

    assert _ids(sel["rerun"]) == ["mut-a", "mut-b"]
    assert sel["carry"] == []
    assert sel["error"]


def test_not_a_repo_fails_closed(tmp_path: Path) -> None:
    sel = delta_select.select(str(tmp_path), "HEAD", "HEAD", SPECS)

    assert _ids(sel["rerun"]) == ["mut-a", "mut-b"]
    assert sel["carry"] == [] and sel["error"]


@pytest.mark.parametrize("bad", [
    {"targets": ["src/a.rs"]},                       # no id
    {"id": "x", "targets": []},                      # no targets
    {"id": "x", "targets": "src/a.rs"},              # not a list
    {"id": "x", "targets": ["../outside.rs"]},       # traversal
    {"id": "x", "targets": ["/abs/a.rs"]},           # absolute
    {"id": "mut-a", "targets": ["src/a.rs"]},        # duplicate id
    "not-a-dict",
])
def test_unparseable_spec_reruns_everything(repo: Path, bad: object) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"README.md": "x\n"}, "docs")

    sel = delta_select.select(str(repo), base, head, [*SPECS, bad])

    assert "mut-a" in _ids(sel["rerun"]) and "mut-b" in _ids(sel["rerun"])
    assert len(sel["rerun"]) == 3
    assert sel["carry"] == []
    assert sel["error"].startswith("spec")


def test_selection_is_deterministic(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"src/a.rs": "z\n"}, "a")

    one = json.dumps(delta_select.select(str(repo), base, head, SPECS), sort_keys=True)
    two = json.dumps(delta_select.select(str(repo), base, head, SPECS), sort_keys=True)
    assert one == two


def test_cli_refuses_traversal_in_spec_path(repo: Path) -> None:
    assert delta_select.main(["--repo", str(repo), "--base", "HEAD",
                              "--specs", "../specs.json", "--json"]) == 2


def test_cli_json(repo: Path, tmp_path: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {"src/b.rs": "q\n"}, "b")
    spec_file = tmp_path / "specs.json"
    spec_file.write_text(json.dumps(SPECS), encoding="utf-8")
    tool = Path(delta_select.__file__)

    out = subprocess.run(
        [sys.executable, str(tool), "--repo", str(repo), "--base", base, "--head", head,
         "--specs", str(spec_file), "--test-glob", "tests/*", "--json"],
        capture_output=True, text=True, check=True,
    )
    sel = json.loads(out.stdout)

    assert _ids(sel["rerun"]) == ["mut-b"]
    assert _ids(sel["carry"]) == ["mut-a"]
    assert sel["production_changed"] is True


def test_repo_subfolder_fails_closed(tmp_path: Path) -> None:
    """MUTATION PROOF: dropping ``_require_toplevel`` lets this carry on a subfolder repo."""
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "sub" / "sub").mkdir()
    (sub / "sub" / "a.py").write_text("x = 1\n", encoding="utf-8")  # pattern also valid from the top
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    out = delta_select.select(str(sub), "HEAD", "HEAD", [{"id": "c", "targets": ["sub/a.py"]}])
    assert out["carry"] == [] and "top of the git repository" in out["error"]


def test_global_inputs_judged_against_each_checks_passed_at(tmp_path: Path) -> None:
    """MUTATION PROOF: computing global hits from base's diff only carries here."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "uv.lock").write_text("v1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "b0")
    b0 = _git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "uv.lock").write_text("v2\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "b1 deps")
    b1 = _git(tmp_path, "rev-parse", "HEAD")
    out = delta_select.select(str(tmp_path), b1, "HEAD",
                              [{"id": "c", "targets": ["a.py"], "passed_at": b0}],
                              global_inputs=["uv.lock"])
    assert out["carry"] == [] and out["rerun"][0]["reason"] == "global-input-changed"
