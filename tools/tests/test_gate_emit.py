"""Tests for gate_emit.py — the thin artifact-emitting orchestrator.

TDD discipline: these tests were written FIRST, before gate_emit.py existed.
All tests are PURE — no real subprocess, no real git, deterministic timestamps.

Coverage:
- RESULT.json written with the pinned schema keys + correct injected counts
- footprint.json reflects in/out partition + withinFootprint
- mutation.json aggregates allNonVacuous (True when all bite, False when one vacuous)
- summary dict shape and values
- out_dir auto-created when it does not exist
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Test helpers / fixtures
# ---------------------------------------------------------------------------

FIXED_UTC = "2026-06-20T12:00:00+00:00"
FAKE_BASELINE_SHA = "aaaaaaaaaaaa"
FAKE_RESULT_SHA = "bbbbbbbbbbbb"
GATE_NAME = "smoke"
COMMAND = "uv run pytest -q"

# A fake runner that returns canned output (40 passed, 2 failed, 1 skipped)
FAKE_OUTPUT = "40 passed, 2 failed, 1 skipped in 3.14s"
FAKE_EXIT_CODE = 1  # non-zero because there are failures


def fake_runner(command: str):
    """Pure fake — never touches subprocess."""
    return FAKE_OUTPUT, FAKE_EXIT_CODE


def fake_runner_passing(command: str):
    """Pure fake — returns all-pass output."""
    return "72 passed in 0.53s", 0


# ---------------------------------------------------------------------------
# Core import
# ---------------------------------------------------------------------------


def test_gate_emit_module_importable():
    """gate_emit must be importable without side-effects."""
    import gate_emit  # noqa: F401


# ---------------------------------------------------------------------------
# RESULT.json schema tests
# ---------------------------------------------------------------------------


def test_result_json_written_with_pinned_schema(tmp_path):
    """RESULT.json must contain every key defined by run_result.build_result."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    result_path = tmp_path / "RESULT.json"
    assert result_path.exists(), "RESULT.json must be written"
    data = json.loads(result_path.read_text(encoding="utf-8"))

    # Pinned schema (from run_result.build_result docstring)
    required_keys = {
        "gateName", "command", "exitCode",
        "passed", "failed", "skipped",
        "stdoutTail", "baselineSha", "resultSha", "utc",
    }
    missing = required_keys - set(data.keys())
    assert not missing, f"RESULT.json missing keys: {missing}"


def test_result_json_correct_counts(tmp_path):
    """RESULT.json must reflect counts parsed from the injected runner output."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "RESULT.json").read_text(encoding="utf-8"))
    assert data["passed"] == 40
    assert data["failed"] == 2
    assert data["skipped"] == 1
    assert data["exitCode"] == FAKE_EXIT_CODE
    assert data["gateName"] == GATE_NAME
    assert data["command"] == COMMAND
    assert data["baselineSha"] == FAKE_BASELINE_SHA
    assert data["resultSha"] == FAKE_RESULT_SHA
    assert data["utc"] == FIXED_UTC


def test_result_json_stdout_tail(tmp_path):
    """stdoutTail in RESULT.json must contain the runner's output."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "RESULT.json").read_text(encoding="utf-8"))
    assert FAKE_OUTPUT in data["stdoutTail"]


# ---------------------------------------------------------------------------
# footprint.json tests
# ---------------------------------------------------------------------------


def test_footprint_json_written(tmp_path):
    """footprint.json must be written by emit_gate_artifacts."""
    import gate_emit

    with patch("footprint.changed_since", return_value=["tools/gate_emit.py"]), \
         patch("footprint.diff_stat", return_value="1 file changed"):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    assert (tmp_path / "footprint.json").exists()


def test_footprint_json_within_footprint_true(tmp_path):
    """withinFootprint must be True when all changed files are inside the declared footprint."""
    import gate_emit

    with patch("footprint.changed_since", return_value=["tools/gate_emit.py"]), \
         patch("footprint.diff_stat", return_value="1 file changed"):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "footprint.json").read_text(encoding="utf-8"))
    assert data["withinFootprint"] is True
    assert summary["withinFootprint"] is True


def test_footprint_json_within_footprint_false(tmp_path):
    """withinFootprint must be False when a changed file is outside the declared footprint."""
    import gate_emit

    # tools/gate_emit.py is inside "tools/", README.md is outside
    changed = ["tools/gate_emit.py", "README.md"]
    with patch("footprint.changed_since", return_value=changed), \
         patch("footprint.diff_stat", return_value="2 files changed"):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "footprint.json").read_text(encoding="utf-8"))
    assert data["withinFootprint"] is False
    assert summary["withinFootprint"] is False
    assert "README.md" in data["outOfFootprint"]


def test_footprint_json_required_keys(tmp_path):
    """footprint.json must contain the keys produced by footprint.manifest."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "footprint.json").read_text(encoding="utf-8"))
    for key in ("footprint", "changed", "inFootprint", "outOfFootprint", "withinFootprint", "diffstat"):
        assert key in data, f"footprint.json missing key: {key!r}"


# ---------------------------------------------------------------------------
# mutation.json tests
# ---------------------------------------------------------------------------


def test_mutation_json_not_written_when_no_records(tmp_path):
    """mutation.json must NOT be written when mutation_records is None."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
            mutation_records=None,
        )

    assert not (tmp_path / "mutation.json").exists()
    assert summary["mutationPath"] is None


def test_mutation_json_all_non_vacuous_true(tmp_path):
    """allNonVacuous must be True when all records have nonVacuous=True."""
    import gate_emit

    records = [
        {"testWentRed": True, "nonVacuous": True},
        {"testWentRed": True, "nonVacuous": True},
    ]

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
            mutation_records=records,
        )

    data = json.loads((tmp_path / "mutation.json").read_text(encoding="utf-8"))
    assert data["allNonVacuous"] is True
    assert data["records"] == records
    assert summary["mutationPath"] is not None


def test_mutation_json_all_non_vacuous_false_when_one_vacuous(tmp_path):
    """allNonVacuous must be False when at least one record has nonVacuous=False."""
    import gate_emit

    records = [
        {"testWentRed": True, "nonVacuous": True},
        {"testWentRed": False, "nonVacuous": False},  # vacuous
    ]

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
            mutation_records=records,
        )

    data = json.loads((tmp_path / "mutation.json").read_text(encoding="utf-8"))
    assert data["allNonVacuous"] is False


def test_mutation_json_empty_list_all_non_vacuous_true(tmp_path):
    """allNonVacuous must be True for an empty records list (vacuous truth / no counter-evidence)."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
            mutation_records=[],
        )

    data = json.loads((tmp_path / "mutation.json").read_text(encoding="utf-8"))
    assert data["allNonVacuous"] is True
    assert data["records"] == []


# ---------------------------------------------------------------------------
# Summary dict tests
# ---------------------------------------------------------------------------


def test_summary_dict_shape(tmp_path):
    """emit_gate_artifacts must return a dict with the documented keys."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    required_keys = {
        "resultPath", "footprintPath", "mutationPath",
        "withinFootprint", "passed", "failed", "skipped", "exitCode",
    }
    missing = required_keys - set(summary.keys())
    assert not missing, f"Summary dict missing keys: {missing}"


# ---------------------------------------------------------------------------
# Path-traversal guard (CWE-23)
# ---------------------------------------------------------------------------


def test_safe_path_rejects_dotdot_traversal():
    """_safe_path must raise ValueError for any path containing '..'."""
    import gate_emit

    with pytest.raises(ValueError, match="refusing path with '\\.\\.'" ):
        gate_emit._safe_path("../../etc/passwd")


def test_safe_path_rejects_dotdot_in_middle():
    """_safe_path must reject '..' even when embedded mid-path."""
    import gate_emit

    with pytest.raises(ValueError):
        gate_emit._safe_path("valid/../../escape")


def test_safe_path_accepts_normal_path(tmp_path):
    """_safe_path must resolve a clean path without raising."""
    import gate_emit

    result = gate_emit._safe_path(str(tmp_path / "sub" / "dir"))
    from pathlib import Path
    assert isinstance(result, Path)


def test_summary_dict_paths_are_pathlike(tmp_path):
    """resultPath and footprintPath in the summary must point to existing files."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    assert Path(summary["resultPath"]).exists()
    assert Path(summary["footprintPath"]).exists()


def test_summary_dict_counts_match_result_json(tmp_path):
    """passed/failed/skipped/exitCode in summary must match RESULT.json values."""
    import gate_emit

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    data = json.loads((tmp_path / "RESULT.json").read_text(encoding="utf-8"))
    assert summary["passed"] == data["passed"]
    assert summary["failed"] == data["failed"]
    assert summary["skipped"] == data["skipped"]
    assert summary["exitCode"] == data["exitCode"]


# ---------------------------------------------------------------------------
# out_dir auto-creation test
# ---------------------------------------------------------------------------


def test_out_dir_auto_created(tmp_path):
    """emit_gate_artifacts must create out_dir if it does not exist."""
    import gate_emit

    nested = tmp_path / "deep" / "nested" / ".kata"
    assert not nested.exists(), "nested dir must not exist before the call"

    with patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=nested,
            runner=fake_runner,
            utc=FIXED_UTC,
        )

    assert nested.exists()
    assert (nested / "RESULT.json").exists()
    assert (nested / "footprint.json").exists()


# ---------------------------------------------------------------------------
# Default runner injection test (runner defaults to run_result.run_gate)
# ---------------------------------------------------------------------------


def test_default_runner_is_run_gate(tmp_path):
    """When no runner is passed, run_result.run_gate must be used (patched so no subprocess)."""
    import gate_emit
    import run_result

    with patch.object(run_result, "run_gate", side_effect=fake_runner_passing) as mock_runner, \
         patch("footprint.changed_since", return_value=[]), \
         patch("footprint.diff_stat", return_value=""):
        gate_emit.emit_gate_artifacts(
            gate_name=GATE_NAME,
            command=COMMAND,
            footprint=["tools/"],
            baseline_sha=FAKE_BASELINE_SHA,
            result_sha=FAKE_RESULT_SHA,
            out_dir=tmp_path,
            utc=FIXED_UTC,
            # NOTE: no runner= arg — should default to run_result.run_gate
        )

    mock_runner.assert_called_once_with(COMMAND)


# ---------------------------------------------------------------------------
# Declared test runners (L43, A11.7, BC-1)
# ---------------------------------------------------------------------------

import os
import subprocess
import sys
import time

import gate_emit

#: Stands in for Vitest: writes the report of the file named first, exits with the code named second.
FAKE_VITEST = """
import json, pathlib, sys
source, code = sys.argv[1], int(sys.argv[2])
assert "--reporter=json" in sys.argv or "--json" in sys.argv
target = pathlib.Path([a for a in sys.argv if a.startswith("--outputFile=")][0].split("=", 1)[1])
print("noise: 7 passed, 8 failed")
if source != "none":
    text = pathlib.Path(source).read_text(encoding="utf-8")
    root = target.parents[2].as_posix()
    target.write_text(text.replace("/project/", root + "/"), encoding="utf-8")
sys.exit(code)
"""
REPORTS = Path(__file__).resolve().parent / "fixtures" / "reports"


def js_runner(sample: str, code: int, runner_id: str = "web", kind: str = "vitest") -> dict:
    source = "none" if sample == "none" else str(REPORTS / f"{kind}-{sample}.json")
    return {
        "id": runner_id, "kind": kind, "command": [sys.executable, "../fake.py", source, str(code)], "cwd": "web",
    }


def python_runner(kind: str, code: str, runner_id: str = "py") -> dict:
    return {"id": runner_id, "kind": kind, "command": [sys.executable, "-c", code]}


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / "project"
    (root / "web").mkdir(parents=True)
    (root / "fake.py").write_text(FAKE_VITEST, encoding="utf-8")
    return root.resolve()


def gate(project: Path, runners, command: str = "", **options) -> tuple[dict, dict]:
    with patch("footprint.changed_since", return_value=[]), patch("footprint.diff_stat", return_value=""):
        summary = gate_emit.emit_gate_artifacts(
            GATE_NAME, command, ["tools/"], FAKE_BASELINE_SHA, FAKE_RESULT_SHA, project / "out",
            utc=FIXED_UTC, runners=runners, root=project, **options,
        )
    return summary, json.loads((project / "out" / "RESULT.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("runners", [None, []])
def test_bc_1_without_runners_the_bytes_are_as_before(project, runners):
    summary, _ = gate(project, runners, COMMAND, runner=fake_runner)
    expected = {
        "gateName": GATE_NAME, "command": COMMAND, "exitCode": 1, "passed": 40, "failed": 2, "skipped": 1,
        "stdoutTail": FAKE_OUTPUT, "baselineSha": FAKE_BASELINE_SHA, "resultSha": FAKE_RESULT_SHA,
        "utc": FIXED_UTC, "parsedCounts": True,
    }
    assert (project / "out" / "RESULT.json").read_text(encoding="utf-8") == json.dumps(expected, indent=2)
    assert "runners" not in summary
    assert not (project / ".kata").exists()


def test_a11_7_counts_per_runner_and_in_total(project):
    (project / "test_x.py").write_text(
        "import pytest\ndef test_a(): pass\ndef test_b(): pass\ndef test_c(): pytest.skip()\n", encoding="utf-8"
    )
    pytest_runner = {
        "id": "py", "kind": "pytest", "command": [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    }
    summary, result = gate(project, [js_runner("good", 0), js_runner("good", 0, "old", "jest"), pytest_runner])
    reports = project / ".kata" / "reports"
    common = {"exitCode": 0, "timedOut": False, "reasons": []}
    assert result["runners"] == [
        {"id": "web", "kind": "vitest", "report": str(reports / "web.json"), "passed": 4, "failed": 0, "skipped": 2, **common},
        {"id": "old", "kind": "jest", "report": str(reports / "old.json"), "passed": 4, "failed": 0, "skipped": 2, **common},
        {"id": "py", "kind": "pytest", "report": None, "passed": 2, "failed": 0, "skipped": 1, **common},
    ]
    assert (result["passed"], result["failed"], result["skipped"]) == (10, 0, 5)
    assert (result["parsedCounts"], result["exitCode"]) == (True, 0)
    assert "fake.py" in result["command"] and " && " in result["command"]
    assert summary["runners"] == result["runners"]
    assert (summary["passed"], summary["exitCode"], summary["parsedCounts"]) == (10, 0, True)


@pytest.mark.parametrize("sample, code, exit_code, reason", [
    ("failing", 0, 1, "exit code 0, but"),  # says passed, but a test failed
    ("good", 3, 3, "no failed test"),  # says failed, but no test did
    ("failing", 1, 1, "exit code 1"),
    ("malformed", 0, 1, "not readable JSON"),
    ("empty", 0, 1, "zero tests"),
    ("none", 0, 1, "wrote no report"),
])
def test_a11_5_each_disagreement_fails_the_gate_and_says_why(project, sample, code, exit_code, reason):
    # The passing runner after it does not hide the failure.
    _, result = gate(project, [js_runner(sample, code), js_runner("good", 0, "last")])
    assert result["exitCode"] == exit_code
    assert any(reason in text for text in result["runners"][0]["reasons"])
    assert "[kata] runner web failed: " in result["stdoutTail"]
    assert result["runners"][1]["reasons"] == []


def test_a11_5_failing_counts_are_shown(project):
    _, result = gate(project, [js_runner("failing", 1)])
    assert (result["passed"], result["failed"], result["parsedCounts"]) == (1, 1, True)


def test_a11_5_an_old_report_is_deleted_first(project):
    gate(project, [js_runner("good", 0)])
    _, result = gate(project, [js_runner("none", 0)])
    assert result["exitCode"] == 1
    assert "wrote no report" in result["runners"][0]["reasons"][0]
    assert result["runners"][0]["passed"] is None


@pytest.mark.parametrize("text, code, counts, passes", [
    ("3 passed, 1 skipped in 0.1s", 0, (3, 0, 1), True),
    ("3 passed, 1 failed in 0.1s", 1, (3, 1, 0), False),
    ("3 passed, 1 failed in 0.1s", 0, (3, 1, 0), False),
    ("3 passed in 0.1s", 2, (3, 0, 0), False),
    ("quiet", 0, (None, None, None), True),
])
def test_a11_7_pytest_is_read_from_its_summary(project, text, code, counts, passes):
    _, result = gate(project, [python_runner("pytest", f"import sys; print({text!r}); sys.exit({code})")])
    entry = result["runners"][0]
    assert (entry["passed"], entry["failed"], entry["skipped"]) == counts
    assert (entry["reasons"] == [], result["exitCode"] == 0) == (passes, passes)
    assert result["parsedCounts"] is (counts[0] is not None)


@pytest.mark.parametrize("code", [0, 4])
def test_a11_7_other_is_judged_by_its_exit_code_and_has_no_counts(project, code):
    _, result = gate(project, [python_runner("other", f"import sys; print('9 passed'); sys.exit({code})")])
    entry = result["runners"][0]
    assert (entry["passed"], entry["failed"], entry["skipped"], entry["exitCode"]) == (None, None, None, code)
    assert (result["exitCode"], result["passed"], result["parsedCounts"]) == (code, 0, False)


def test_a11_7_a_given_command_runs_too_and_must_pass(project):
    ran = []

    def failing(command):
        ran.append(command)
        return "1 failed, 5 passed", 6

    _, result = gate(project, [js_runner("good", 0)], COMMAND, runner=failing)
    assert (ran, result["command"], result["exitCode"]) == ([COMMAND], COMMAND, 6)
    assert (result["passed"], result["failed"]) == (4, 0)


@pytest.mark.parametrize("command_exit, exit_code", [(6, 6), (0, 3)])
def test_a11_7_the_exit_code_is_that_of_the_first_failure(project, command_exit, exit_code):
    runners = [js_runner("good", 3), js_runner("failing", 1, "second")]
    _, result = gate(project, runners, COMMAND, runner=lambda command: ("", command_exit))
    assert result["exitCode"] == exit_code


def test_a11_7_text_command_runs_in_its_folder(project):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    entry = {"id": "t", "kind": "pytest", "command": 'pwd && echo "2 passed" | cat', "cwd": "web"}
    _, result = gate(project, [entry])
    assert result["stdoutTail"].splitlines()[0] == str(project / "web")
    assert (result["passed"], result["command"]) == (2, entry["command"])


@pytest.mark.parametrize("command, cwd", [(["no-such-program-here"], "."), ([sys.executable], "gone"), (["a\0b"], ".")])
def test_a11_5_a_runner_that_cannot_start_fails(project, command, cwd):
    _, result = gate(project, [{"id": "x", "kind": "other", "command": command, "cwd": cwd}])
    assert result["exitCode"] == 127
    assert "could not start" in result["stdoutTail"]


def test_a11_5_a_timeout_fails_and_stops_the_whole_group(project, monkeypatch):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    monkeypatch.setattr(gate_emit, "RUNNER_TIMEOUT_S", 1.5)
    # The child of the runner would write the file after the timeout.
    child = "import time, pathlib; pathlib.Path('started').touch(); time.sleep(3); pathlib.Path('late').touch()"
    code = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
    started = time.monotonic()
    _, result = gate(project, [python_runner("other", code)])
    assert time.monotonic() - started < 3
    entry = result["runners"][0]
    assert (result["exitCode"], entry["timedOut"], entry["reasons"]) == (124, True, ["stopped after 1.5 seconds"])
    assert (project / "started").exists()
    time.sleep(3)
    assert not (project / "late").exists()


def test_a11_5_command_forms(monkeypatch):
    assert gate_emit._argv("a b | c") == (["/bin/sh", "-c", "a b | c"] if os.name != "nt" else gate_emit._argv("a b | c"))
    monkeypatch.setattr(gate_emit.shutil, "which", lambda name: {"npx": "C:\\node\\npx.cmd"}.get(name))
    assert gate_emit._argv(["npx", "jest"]) == ["C:\\node\\npx.cmd", "jest"]
    assert gate_emit._argv(["./run", "x"]) == ["./run", "x"]
    monkeypatch.setattr(gate_emit, "os", SimpleNamespace(name="nt", environ={"ComSpec": "C:\\cmd.exe"}))
    assert gate_emit._argv('a "b" | c') == 'C:\\cmd.exe /d /s /c "a "b" | c"'


# --- the command line ---


def command_line(project: Path, *options: str) -> list[str]:
    return ["--gate-name", "g", "--footprint", ".", "--baseline", "HEAD", "--result", "HEAD", *options]


@pytest.fixture
def repository(project, monkeypatch) -> Path:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "start"]):
        subprocess.run([*git, *args], cwd=project, check=True, capture_output=True)
    monkeypatch.chdir(project)
    return project


def write_config(project: Path, config) -> str:
    (project / "kata.config").write_text(json.dumps(config), encoding="utf-8")
    return "kata.config"


@pytest.mark.parametrize("sample, code, status", [("good", 0, 0), ("failing", 0, 1), ("good", 1, 1)])
def test_a11_7_command_line_with_runners(repository, capsys, sample, code, status):
    config = write_config(repository, {"testRunners": [js_runner(sample, code)]})
    assert gate_emit.main(command_line(repository, "--runners", config)) == status
    summary = json.loads(capsys.readouterr().out)
    result = json.loads((repository / ".kata" / "RESULT.json").read_text(encoding="utf-8"))
    assert summary["runners"] == result["runners"]
    assert result["runners"][0]["report"] == str(repository / ".kata" / "reports" / "web.json")


def test_a11_7_command_line_without_declared_runners_works_as_before(repository, capsys):
    config = write_config(repository, {})
    command = f'"{sys.executable}" -c "print(\'3 passed\')"'
    assert gate_emit.main(command_line(repository, "--runners", config, "--command", command)) == 0
    assert "runners" not in json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("options", [[], ["--runners", "kata.config"]])
def test_a11_7_command_line_needs_something_to_run(repository, options):
    write_config(repository, {})
    with pytest.raises(SystemExit) as stop:
        gate_emit.main(command_line(repository, *options))
    assert stop.value.code == 2


@pytest.mark.parametrize("config", [[], {"testRunners": [{"id": "web", "kind": "vitest", "command": "npx vitest"}]}])
def test_a11_5_command_line_stops_on_a_bad_config(repository, config):
    name = write_config(repository, config)
    with pytest.raises(ValueError):
        gate_emit.main(command_line(repository, "--runners", name, "--command", "true"))
    assert not (repository / ".kata").exists()
