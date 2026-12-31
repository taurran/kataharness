import pytest

import mutation_check


def test_mutation_verdict_nonvacuous_when_baseline_passed_mutated_failed():
    """green before, red after mutation → non-vacuous proof."""
    result = mutation_check.mutation_verdict(True, False)
    assert result["testWentRed"] is True
    assert result["nonVacuous"] is True


def test_mutation_verdict_vacuous_when_both_passed():
    """test still passes after mutation → vacuous (no bite)."""
    result = mutation_check.mutation_verdict(True, True)
    assert result["testWentRed"] is False
    assert result["nonVacuous"] is False


def test_mutation_verdict_nonvacuous_false_when_baseline_failed():
    """baseline already failed → can't claim non-vacuity."""
    result = mutation_check.mutation_verdict(False, False)
    assert result["testWentRed"] is False
    assert result["nonVacuous"] is False


def test_apply_line_removal_removes_first_occurrence():
    """Removes the first exact occurrence of target_line from source."""
    result = mutation_check.apply_line_removal("a\nB\nc\n", "B")
    assert "B" not in result
    assert "a" in result
    assert "c" in result


def test_apply_line_removal_raises_for_absent_line():
    """Raises ValueError if target_line is not present in source."""
    try:
        mutation_check.apply_line_removal("a\nB\nc\n", "Z")
        assert False, "Expected ValueError"
    except ValueError:
        pass


# ---------------------------------------------------------------------------
# FIX A1 BC tests — cwd kwarg added to run_named_test (BC: default None)
# ---------------------------------------------------------------------------


def test_run_named_test_accepts_cwd_kwarg():
    """run_named_test accepts cwd kwarg without error; cwd is forwarded to subprocess (FIX A1)."""
    from unittest.mock import MagicMock, patch

    mock_result = MagicMock()
    mock_result.returncode = 0
    with patch("subprocess.run", return_value=mock_result) as mock_run:
        result = mutation_check.run_named_test(
            "tests/test_foo.py", "test_bar", cwd="/tmp/clone"
        )
    assert result is True
    call_kwargs = mock_run.call_args[1]
    assert call_kwargs.get("cwd") == "/tmp/clone", (
        "FIX A1: cwd kwarg must be forwarded to subprocess.run"
    )


def test_run_named_test_cwd_none_is_bc_default():
    """run_named_test with cwd=None passes cwd=None to subprocess (BC, FIX A1)."""
    from unittest.mock import MagicMock, patch

    mock_result = MagicMock()
    mock_result.returncode = 0
    with patch("subprocess.run", return_value=mock_result) as mock_run:
        mutation_check.run_named_test("tests/test_foo.py", "test_bar")

    call_kwargs = mock_run.call_args[1]
    assert call_kwargs.get("cwd") is None, (
        "BC: cwd=None → subprocess.run must receive cwd=None (unchanged behavior)"
    )


# ---------------------------------------------------------------------------
# Q-4 timeout tests — a hung pytest subprocess must go RED, never hang (D136)
# ---------------------------------------------------------------------------


def test_run_named_test_timeout_returns_false(capsys):
    """Q-4: subprocess.TimeoutExpired → False (failure-shaped), never an unhandled raise."""
    import subprocess
    from unittest.mock import patch

    boom = subprocess.TimeoutExpired(cmd="uv run pytest", timeout=0.01)
    with patch("subprocess.run", side_effect=boom):
        result = mutation_check.run_named_test(
            "tests/test_foo.py", "test_bar", timeout=0.01
        )
    assert result is False, "a timed-out gate run must be a FAILURE verdict (gate red)"
    captured = capsys.readouterr()
    assert "[kata] gate runner timeout" in captured.err


def test_run_named_test_forwards_default_timeout_600():
    """The default 600s timeout is forwarded to subprocess.run (bounded, overridable)."""
    from unittest.mock import MagicMock, patch

    mock_result = MagicMock()
    mock_result.returncode = 0
    with patch("subprocess.run", return_value=mock_result) as mock_run:
        mutation_check.run_named_test("tests/test_foo.py", "test_bar")

    call_kwargs = mock_run.call_args[1]
    assert call_kwargs.get("timeout") == 600.0, (
        "Q-4: run_named_test must bound the subprocess with a 600s default timeout"
    )


def test_run_named_test_env_is_sanitized_surgically(monkeypatch, tmp_path):
    """DET-09 (adval R1): the SCORING path strips PYTEST_ADDOPTS and blocks the
    nondeterminism plugin via `-p no:randomly`, but KEEPS plugin autoload so a
    target's pytest-asyncio/mock/django tests aren't deflated under the gate."""
    import mutation_check

    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(*args, **kwargs):
        seen["argv"] = args[0] if args else kwargs.get("args")
        seen["env"] = kwargs.get("env")
        return _Ok()

    monkeypatch.setattr(mutation_check.subprocess, "run", spy_run)
    mutation_check.run_named_test(str(tmp_path / "t.py"), "test_x")
    env = seen.get("env") or {}
    assert "PYTEST_ADDOPTS" not in env, "PYTEST_ADDOPTS must be stripped"
    # autoload is NOT disabled (surgical — keep plugins for target parity)
    assert "PYTEST_DISABLE_PLUGIN_AUTOLOAD" not in env
    assert "-p" in seen["argv"] and "no:randomly" in seen["argv"], (
        "the scoring path blocks the one nondeterminism plugin by argv"
    )


def test_run_named_test_sanitized_env_composes_with_cwd_pythonpath(monkeypatch, tmp_path):
    """The cwd PYTHONPATH prepend composes on top of the sanitized env (DET-09)."""
    import mutation_check

    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(*args, **kwargs):
        seen.update(kwargs)
        return _Ok()

    monkeypatch.setattr(mutation_check.subprocess, "run", spy_run)
    mutation_check.run_named_test(str(tmp_path / "t.py"), "test_x", cwd=str(tmp_path))
    env = seen.get("env") or {}
    assert "PYTEST_ADDOPTS" not in env
    assert str(tmp_path) in env.get("PYTHONPATH", "")


# ---------------------------------------------------------------------------
# KATA_CHECK_PYTHON: the Python of the prepared environment (codex-host-parity L29)
# ---------------------------------------------------------------------------


def _argv_and_env(monkeypatch, cwd=None):
    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return _Ok()

    monkeypatch.setattr(mutation_check.subprocess, "run", spy_run)
    assert mutation_check.run_named_test("t.py", "test_x", cwd=cwd) is True
    return seen["argv"], seen["env"]


def test_l29_named_test_uses_the_check_python_when_set(monkeypatch):
    """Only the program changes; every other argument, the folder and the environment stay."""
    import os

    monkeypatch.delenv("KATA_CHECK_PYTHON", raising=False)
    plain_argv, plain_env = _argv_and_env(monkeypatch, cwd="/clone")
    monkeypatch.setenv("KATA_CHECK_PYTHON", "/env/bin/python")
    argv, env = _argv_and_env(monkeypatch, cwd="/clone")

    assert plain_argv[:3] == ["uv", "run", "pytest"]
    assert argv == ["/env/bin/python", "-m", "pytest", *plain_argv[3:]]
    assert env == {**plain_env, "KATA_CHECK_PYTHON": "/env/bin/python"}
    assert env["PYTHONPATH"].split(os.pathsep)[0] == "/clone"


def test_bc_9_named_test_command_is_unchanged_without_the_variable(monkeypatch):
    for value in (None, ""):
        if value is None:
            monkeypatch.delenv("KATA_CHECK_PYTHON", raising=False)
        else:
            monkeypatch.setenv("KATA_CHECK_PYTHON", value)
        argv, _ = _argv_and_env(monkeypatch)
        assert argv == ["uv", "run", "pytest", "-p", "no:randomly", "t.py::test_x", "-q"]


def test_l29_named_test_really_runs_with_that_python(monkeypatch, tmp_path):
    import sys

    (tmp_path / "test_s.py").write_text(
        "import sys\n\n\ndef test_exe():\n    assert sys.executable == " + repr(sys.executable)
        + "\n\n\ndef test_bad():\n    assert False\n", encoding="utf-8")
    monkeypatch.setenv("KATA_CHECK_PYTHON", sys.executable)
    monkeypatch.setenv("PATH", "")  # uv could not be found
    assert mutation_check.run_named_test("test_s.py", "test_exe", cwd=str(tmp_path)) is True
    assert mutation_check.run_named_test("test_s.py", "test_bad", cwd=str(tmp_path)) is False


# --------------------------------------------------------------------------- #
# A mutant with a syntax error proves nothing
# --------------------------------------------------------------------------- #


def test_a_mutant_that_does_not_parse_is_no_proof():
    assert mutation_check.mutation_verdict(True, False, False) == {"testWentRed": True, "nonVacuous": False}
    for known in (True, None):
        assert mutation_check.mutation_verdict(True, False, known) == {"testWentRed": True, "nonVacuous": True}


@pytest.mark.parametrize(("suffix", "source", "expected"), [
    (".py", "x = 1\n", True), (".PY", "x = (\n", False), (".py", "\ufeffx = 1\r\n", True), (".py", "return 1\n", False), (".py", "x = '\0'\n", False),
    (".ts", "const x: number = 1;\n", True), (".ts", "const x: number = {;\n", False), (".js", "const x = <b/>;\n", True), (".mjs", "f(\n", False),
    (".go", "package main\n", None), (".tf", "}{\n", None), ("", "x = (\n", None),
])
def test_parses_knows_python_typescript_and_javascript(suffix, source, expected):
    assert mutation_check.parses(source, suffix) is expected


def test_plant_names_the_line_and_what_became_of_the_file():
    text = "def f(a):\n    for _ in a:\n        a += 1\n    a += 2\n    return a\n"
    assert mutation_check.plant(text, "    a += 2", ".py") == (text.replace("    a += 2\n", ""), {"lineNumber": 4, "mutantParses": True})
    mutated, facts = mutation_check.plant(text, "    for _ in a:", ".py")
    assert facts == {"lineNumber": 2, "mutantParses": False} and mutated == text.replace("    for _ in a:\n", "")
    assert mutation_check.plant("package a\nfunc f() {\n}\n", "}", ".go")[1] == {"lineNumber": 3, "mutantParses": None}
    assert mutation_check.plant("function f() {\n  return 1;\n}\n", "}", ".js")[1]["mutantParses"] is False


@pytest.mark.parametrize("ending", ["\n", "\r\n", ""])
def test_the_only_line_of_a_block_makes_room_for_pass(ending):
    """Without anything in the block every test goes red, whatever it looks at."""
    mutated, facts = mutation_check.plant(f"def f():\n    return 1{ending}", "    return 1", ".py")
    assert mutated == f"def f():\n    pass{ending}"
    assert facts == {"lineNumber": 2, "mutantParses": True, "replacedBy": "    pass"}


@pytest.mark.parametrize(("head", "instead"), [("if a:  # why", "if False:"), ("while a:", "while False:"), ("for a in b:", None), ("iffy = [", None)])
def test_the_head_of_a_condition_makes_room_for_false(head, instead):
    """What it guards never happens then, which is what the proof of a guard is about."""
    rest = "        return 1\n" if head.endswith((":", "why")) else "        1]\n"
    mutated, facts = mutation_check.plant(f"def f(a):\n    {head}\n{rest}    return 2\n", f"    {head}", ".py")
    assert facts.get("replacedBy") == (instead and f"    {instead}") and facts["mutantParses"] is (instead is not None)
    assert mutated == f"def f(a):\n{f'    {instead}' + chr(10) if instead else ''}{rest}    return 2\n"


def test_a_file_that_this_python_cannot_read_is_not_judged():
    """The project may use syntax that Kata's own Python does not know."""
    assert mutation_check.plant("x = 1\nmatch match match\n", "x = 1", ".py")[1] == {"lineNumber": 1, "mutantParses": None}
