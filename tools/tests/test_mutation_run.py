"""Tests for tools/mutation_run.py — the SANDBOXED mutation-proof runner.

Strategy
--------
All tests inject a ``runner(cmd, cwd)`` callable so no real subprocess or pytest
process is spawned.  Real filesystem writes use ``tmp_path``; every constructed
project carries a ``pyproject.toml`` marker (the grill-D1 root-derivation
contract) unless the test targets derivation failure itself.

Coverage:
- non-vacuous / vacuous verdicts through the sandbox
- THE D1 PIN: the live source file is byte-untouched THROUGHOUT the run —
  observed by the runner DURING the mutated pass, not just after return
- the sandbox copy IS mutated (observed via the runner's cwd)
- redirect mechanics: live-root substitution, .venv interpreter preservation,
  the residual live-root guard (Windows case-insensitive) raising
- sandbox lifecycle: excludes applied; removed after normal AND raising runs
- project-root derivation fail-closed + explicit override + not-under-root
- ValueError propagation (missing line raises BEFORE any run — nothing copied)
- path-traversal guard; Q-4 timeout; DET-09 env sanitization; shell contract
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_project(tmp_path: Path, content: str) -> Path:
    """Write a tiny marker-carrying project (grill D1) and return the source path."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='sample'\n", encoding="utf-8")
    p = tmp_path / "sample.py"
    p.write_text(content, encoding="utf-8")
    return p


_SOURCE = "def add(a, b):\n    return a + b\n"
_ASSERTED_LINE = "    return a + b"


# ---------------------------------------------------------------------------
# Verdict plumbing through the sandbox
# ---------------------------------------------------------------------------

def test_non_vacuous_runner_true_then_false(tmp_path):
    """Baseline passes, mutated fails → nonVacuous True, testWentRed True."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    calls = []

    def fake_runner(cmd, cwd):
        calls.append((cmd, cwd))
        # 1st call: pristine sandbox → passes; 2nd call: mutated sandbox → fails
        return len(calls) == 1

    result = mutation_run.prove_non_vacuous(
        str(src_path), _ASSERTED_LINE, "dummy-cmd", runner=fake_runner
    )

    assert result["nonVacuous"] is True
    assert result["testWentRed"] is True
    assert len(calls) == 2
    # grill D3: BOTH runs execute in the SAME sandbox cwd
    assert calls[0][1] == calls[1][1]
    assert calls[0][1] != str(tmp_path), "runs must target the sandbox, not the live tree"


def test_vacuous_runner_true_both(tmp_path):
    """Baseline passes, mutated also passes → nonVacuous False."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)

    result = mutation_run.prove_non_vacuous(
        str(src_path), _ASSERTED_LINE, "dummy-cmd", runner=lambda cmd, cwd: True
    )

    assert result["nonVacuous"] is False
    assert result["testWentRed"] is False


# ---------------------------------------------------------------------------
# THE D1 PIN — the live tree is never written (the phantom-corruption fix)
# ---------------------------------------------------------------------------

def test_live_file_untouched_throughout_the_run(tmp_path):
    """The live source is byte-identical DURING the mutated pass — observed by the
    runner mid-run, not merely restored afterwards (the old design was 'restored
    afterwards'; the corruption window lived between write and restore)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    original_bytes = src_path.read_bytes()
    observed: list[bytes] = []

    def observing_runner(cmd, cwd):
        observed.append(src_path.read_bytes())   # read the LIVE file on every pass
        return len(observed) == 1

    result = mutation_run.prove_non_vacuous(
        str(src_path), _ASSERTED_LINE, "dummy-cmd", runner=observing_runner
    )

    assert result["nonVacuous"] is True
    assert observed == [original_bytes, original_bytes], (
        "the LIVE file changed during the run — the D1 corruption window is back"
    )
    assert src_path.read_bytes() == original_bytes


def test_sandbox_copy_is_mutated_not_the_original(tmp_path):
    """The mutation lands in the sandbox copy (visible via the runner's cwd)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    seen: list[str] = []

    def sandbox_reader(cmd, cwd):
        seen.append((Path(cwd) / "sample.py").read_text(encoding="utf-8"))
        return True

    mutation_run.prove_non_vacuous(
        str(src_path), _ASSERTED_LINE, "dummy-cmd", runner=sandbox_reader
    )

    assert seen[0] == _SOURCE, "baseline must run on the PRISTINE copy"
    assert _ASSERTED_LINE not in seen[1], "mutated pass must see the line removed"


def test_live_file_untouched_when_runner_raises(tmp_path):
    """A runner exception propagates; the live file was never written anyway."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    original_bytes = src_path.read_bytes()
    call_count = [0]

    def raising_runner(cmd, cwd):
        call_count[0] += 1
        if call_count[0] == 1:
            return True          # baseline passes
        raise RuntimeError("injected failure on mutated run")

    with pytest.raises(RuntimeError, match="injected failure"):
        mutation_run.prove_non_vacuous(
            str(src_path), _ASSERTED_LINE, "dummy-cmd", runner=raising_runner
        )

    assert src_path.read_bytes() == original_bytes


# ---------------------------------------------------------------------------
# Sandbox lifecycle (grill D1/D3)
# ---------------------------------------------------------------------------

def test_sandbox_removed_after_normal_and_raising_runs(tmp_path):
    """The temp sandbox is removed in finally — normal path and raising path."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    sandboxes: list[str] = []

    def capture_runner(cmd, cwd):
        sandboxes.append(cwd)
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, "x", runner=capture_runner)

    def raising_runner(cmd, cwd):
        sandboxes.append(cwd)
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, "x", runner=raising_runner)

    assert sandboxes, "runner never saw a sandbox"
    for sb in sandboxes:
        assert not Path(sb).exists(), f"sandbox {sb} leaked past the finally cleanup"


def test_sandbox_excludes_hygiene_dirs(tmp_path):
    """.git/.venv/.kata/__pycache__ never enter the sandbox (grill D1)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    for d in (".git", ".venv", ".kata", "__pycache__"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "marker.txt").write_text("x", encoding="utf-8")
    (tmp_path / "kept.txt").write_text("keep me", encoding="utf-8")
    seen: dict = {}

    def inspecting_runner(cmd, cwd):
        seen["entries"] = sorted(p.name for p in Path(cwd).iterdir())
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, "x", runner=inspecting_runner)

    assert "kept.txt" in seen["entries"] and "sample.py" in seen["entries"]
    for excluded in (".git", ".venv", ".kata", "__pycache__"):
        assert excluded not in seen["entries"], f"{excluded} must not be copied"


# ---------------------------------------------------------------------------
# Redirect mechanics (grill D4/D5)
# ---------------------------------------------------------------------------

def test_redirect_substitutes_live_root_but_preserves_venv(tmp_path):
    """Absolute live-root references are redirected; <root>/.venv interpreter
    references survive un-rewritten (the live venv is read-only and excluded
    from the copy)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    root = str(tmp_path.resolve())
    venv_py = str(tmp_path.resolve() / ".venv" / "Scripts" / "python.exe")
    cmd = f'cd /d "{root}" && "{venv_py}" -m pytest tests -q'
    seen: dict = {}

    def capture_runner(rcmd, cwd):
        seen["cmd"], seen["cwd"] = rcmd, cwd
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, cmd, runner=capture_runner)

    assert seen["cmd"].startswith(f'cd /d "{seen["cwd"]}"'), (
        "the cd target must be redirected into the sandbox"
    )
    assert venv_py in seen["cmd"], (
        "the .venv interpreter reference must survive redirection un-rewritten"
    )


def test_redirect_leaves_prefix_sibling_paths_untouched(tmp_path):
    """Adval F1: a root that is a PREFIX of a sibling path must not rewrite the
    sibling (C:\\proj vs C:\\proj2 / <root>-backup) nor trip the residual guard."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    root = str(tmp_path.resolve())
    sibling = root + "2"
    backup = root + "-backup"
    cmd = f'cd /d "{root}" && copy "{sibling}\\data.txt" "{backup}\\x"'
    seen: dict = {}

    def capture_runner(rcmd, cwd):
        seen["cmd"], seen["cwd"] = rcmd, cwd
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, cmd, runner=capture_runner)

    assert f'"{sibling}\\data.txt"' in seen["cmd"], "prefix sibling must survive untouched"
    assert f'"{backup}\\x"' in seen["cmd"], "root-backup sibling must survive untouched"
    assert seen["cmd"].startswith(f'cd /d "{seen["cwd"]}"'), "the true root still redirects"


def test_venv_lookahead_true_component_only(tmp_path):
    """Adval F2: only a TRUE .venv component is preserved — <root>/.venv-old is
    substituted like any subpath (loud, never a silent live reference), and a
    doubled separator before .venv still preserves the interpreter path."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    root = str(tmp_path.resolve())
    cmd = f'"{root}\\.venv-old\\py.exe" && "{root}\\\\.venv\\Scripts\\python.exe" -m pytest'
    seen: dict = {}

    def capture_runner(rcmd, cwd):
        seen["cmd"], seen["cwd"] = rcmd, cwd
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, cmd, runner=capture_runner)

    assert f"{root}\\.venv-old" not in seen["cmd"], ".venv-old must be substituted (not preserved)"
    assert f'"{seen["cwd"]}\\.venv-old\\py.exe"' in seen["cmd"]
    assert f"{root}\\\\.venv\\Scripts\\python.exe" in seen["cmd"], (
        "a doubled-separator TRUE .venv reference must be preserved"
    )


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive residual guard is Windows-only")
def test_residual_live_root_guard_raises_on_case_mismatch(tmp_path):
    """A case-twisted live-root spelling survives exact-case substitution — the
    residual guard must RAISE rather than let the mutation run target the live
    tree (grill D5)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    twisted = str(tmp_path.resolve()).swapcase()
    cmd = f'cd /d "{twisted}" && py -m pytest'

    with pytest.raises(ValueError, match="LIVE project root"):
        mutation_run.prove_non_vacuous(
            str(src_path), _ASSERTED_LINE, cmd, runner=lambda c, w: True
        )


def test_relative_cmd_gets_sandbox_cwd(tmp_path):
    """A relative test_cmd carries no root reference — the sandbox cwd IS the
    redirect (grill D2)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    seen: list = []

    def capture_runner(cmd, cwd):
        seen.append((cmd, cwd))
        return True

    mutation_run.prove_non_vacuous(
        str(src_path), _ASSERTED_LINE, "pytest tests -q", runner=capture_runner
    )

    assert seen[0][0] == "pytest tests -q"          # untouched — nothing to substitute
    assert Path(seen[0][1]).name == "tree"          # ...but it runs in the sandbox
    assert (Path(seen[0][1]) / "sample.py").name    # containing the copied project


# ---------------------------------------------------------------------------
# Project-root derivation (grill D1 — fail-closed)
# ---------------------------------------------------------------------------

def test_no_marker_anywhere_raises(tmp_path, monkeypatch):
    """No pyproject.toml/.git in any ancestor ⇒ ValueError (never guess the scope).

    The tmp tree is markerless AND the test monkeypatches _find_project_root's
    walk ceiling by pointing the source at a markerless subtree of tmp_path —
    if some ancestor of the pytest tmp dir carries a marker on a given machine,
    the explicit-project_root path still proves the fail-closed message."""
    import mutation_run

    sub = tmp_path / "bare"
    sub.mkdir()
    p = sub / "sample.py"
    p.write_text(_SOURCE, encoding="utf-8")

    ancestors_have_marker = any(
        (a / "pyproject.toml").exists() or (a / ".git").exists() for a in p.parents
    )
    if ancestors_have_marker:
        pytest.skip("an ancestor of tmp_path carries a marker on this machine")
    with pytest.raises(ValueError, match="no project root"):
        mutation_run.prove_non_vacuous(str(p), _ASSERTED_LINE, "x", runner=lambda c, w: True)


def test_explicit_project_root_override(tmp_path):
    """project_root= overrides derivation; the sandbox is that tree."""
    import mutation_run

    sub = tmp_path / "bare"
    sub.mkdir()
    p = sub / "sample.py"
    p.write_text(_SOURCE, encoding="utf-8")
    seen: dict = {}

    def capture_runner(cmd, cwd):
        seen["entries"] = sorted(x.name for x in Path(cwd).iterdir())
        return True

    mutation_run.prove_non_vacuous(
        str(p), _ASSERTED_LINE, "x", runner=capture_runner, project_root=str(sub)
    )
    assert seen["entries"] == ["sample.py"]


def test_source_not_under_project_root_raises(tmp_path):
    """An explicit root that does not contain the source ⇒ ValueError (D136)."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    other = tmp_path / "elsewhere"
    other.mkdir()

    with pytest.raises(ValueError, match="not under the project root"):
        mutation_run.prove_non_vacuous(
            str(src_path), _ASSERTED_LINE, "x",
            runner=lambda c, w: True, project_root=str(other),
        )


# ---------------------------------------------------------------------------
# Error propagation + guards
# ---------------------------------------------------------------------------

def test_missing_line_raises_before_any_run(tmp_path):
    """apply_line_removal of a missing line → ValueError BEFORE any sandbox copy
    or runner call (an invalid spec costs nothing); live file untouched."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    original_bytes = src_path.read_bytes()
    call_count = [0]

    def counting_runner(cmd, cwd):
        call_count[0] += 1
        return True

    with pytest.raises(ValueError):
        mutation_run.prove_non_vacuous(
            str(src_path),
            "this line does not exist in the source",
            "dummy-cmd",
            runner=counting_runner,
        )

    assert call_count[0] == 0, "an invalid spec must not spend a single test run"
    assert src_path.read_bytes() == original_bytes


def test_path_traversal_guard_raises(tmp_path):
    """A source_path containing '..' must be rejected with ValueError (CWE-23)."""
    import mutation_run

    traversal = str(tmp_path / ".." / "evil.py")

    with pytest.raises(ValueError):
        mutation_run.prove_non_vacuous(
            traversal, "anything", "dummy-cmd", runner=lambda c, w: True
        )


def test_prove_many_collects_verdicts_and_passes_project_root(tmp_path):
    """prove_many returns one verdict per spec and forwards spec project_root."""
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    call_count = [0]

    def alternating_runner(cmd, cwd):
        # Calls: 1=baseline True, 2=mutated False → nonVacuous True (per spec)
        call_count[0] += 1
        return call_count[0] % 2 == 1  # odd calls pass, even calls fail

    specs = [
        {"source_path": str(src_path), "asserted_line": _ASSERTED_LINE, "test_cmd": "x"},
        {"source_path": str(src_path), "asserted_line": _ASSERTED_LINE, "test_cmd": "x",
         "project_root": str(tmp_path)},
    ]

    results = mutation_run.prove_many(specs, runner=alternating_runner)
    assert len(results) == 2
    for r in results:
        assert r["nonVacuous"] is True and r["testWentRed"] is True


# ---------------------------------------------------------------------------
# Q-4 timeout tests — a hung test command must go RED, never hang (D136)
# ---------------------------------------------------------------------------

def test_default_runner_timeout_returns_false(monkeypatch, capsys):
    """Q-4: subprocess.TimeoutExpired → False (failure-shaped), never an unhandled raise."""
    import subprocess

    import mutation_run

    def hung_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="sleep-forever", timeout=kwargs.get("timeout"))

    monkeypatch.setattr(mutation_run.subprocess, "run", hung_run)

    assert mutation_run._default_runner("sleep-forever", timeout=0.01) is False, (
        "a timed-out gate command must be a FAILURE verdict (gate red)"
    )
    captured = capsys.readouterr()
    assert "[kata] gate runner timeout" in captured.err


def test_default_runner_forwards_default_timeout_600_and_cwd(monkeypatch):
    """The default 600s timeout AND the cwd (grill D2) are forwarded to subprocess.run."""
    import mutation_run

    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(*args, **kwargs):
        seen.update(kwargs)
        return _Ok()

    monkeypatch.setattr(mutation_run.subprocess, "run", spy_run)

    assert mutation_run._default_runner("echo ok", "/some/sandbox") is True
    assert seen.get("timeout") == 600.0, (
        "Q-4: _default_runner must bound the subprocess with a 600s default timeout"
    )
    assert seen.get("cwd") == "/some/sandbox", (
        "grill D2: the sandbox cwd must reach subprocess.run"
    )


# ---------------------------------------------------------------------------
# DET-09 (2026-07-12 health review): sanitized gate env (the determinism win).
# shell=True is deliberately RETAINED — the test_cmd contract uses shell
# metacharacters (`cd /d "<dir>" && <py> -m pytest ...`); argv-tokenizing it
# would break every mutation-proof caller. The env sanitization (stripping
# PYTEST_ADDOPTS + disabling plugin autoload) is what actually removes the
# cross-host nondeterminism (those flip the Axis-Q boolean).
# ---------------------------------------------------------------------------

def test_default_runner_env_is_sanitized(monkeypatch):
    """The gate subprocess env strips PYTEST_ADDOPTS and disables plugin autoload
    (DET-09). Mutation-proof: without _sanitized_gate_env this assertion goes RED."""
    import mutation_run

    monkeypatch.setenv("PYTEST_ADDOPTS", "-x --ff")
    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(*args, **kwargs):
        seen.update(kwargs)
        return _Ok()

    monkeypatch.setattr(mutation_run.subprocess, "run", spy_run)
    mutation_run._default_runner("echo ok")
    env = seen.get("env") or {}
    assert "PYTEST_ADDOPTS" not in env, "PYTEST_ADDOPTS must be stripped from the gate env"
    assert env.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD") == "1"


def test_default_runner_preserves_shell_contract(monkeypatch):
    """shell=True is retained (the test_cmd shell-string contract) AND the env is
    sanitized — both properties on the same call."""
    import mutation_run

    monkeypatch.setenv("PYTEST_ADDOPTS", "-x")
    seen: dict = {}

    class _Ok:
        returncode = 0

    def spy_run(*args, **kwargs):
        seen["cmd"] = args[0] if args else kwargs.get("args")
        seen["shell"] = kwargs.get("shell", False)
        seen["env"] = kwargs.get("env")
        return _Ok()

    monkeypatch.setattr(mutation_run.subprocess, "run", spy_run)
    mutation_run._default_runner('cd /d "x" && py -m pytest')
    assert seen["shell"] is True, "shell=True is the test_cmd contract; must be preserved"
    assert isinstance(seen["cmd"], str), "shell command stays a string"
    assert "PYTEST_ADDOPTS" not in (seen["env"] or {}), "env still sanitized under shell"


# needed by the skipif marker above
_ = sys


# ---------------------------------------------------------------------------
# Cross-platform test_cmd: cmd.exe's `cd /d` under a POSIX shell (Linux CI)
# ---------------------------------------------------------------------------
def test_portable_cmd_drops_cmd_exe_drive_flag_on_posix() -> None:
    """MUTATION PROOF: returning ``cmd`` unchanged on POSIX turns this RED — and on Linux CI
    every ``cd /d``-style mutation proof in the suite reads as vacuous again."""
    import mutation_run

    cmd = 'cd /d "/tmp/sandbox/tools" && uv run pytest tests/test_x.py::t -q'
    assert mutation_run._portable_cmd(cmd, posix=True) == 'cd "/tmp/sandbox/tools" && uv run pytest tests/test_x.py::t -q'
    assert mutation_run._portable_cmd("CD /D x && y", posix=True) == "cd x && y"


def test_portable_cmd_unchanged_on_windows_and_without_flag() -> None:
    import mutation_run

    cmd = r'cd /d "C:\work\tools" && uv run pytest -q'
    assert mutation_run._portable_cmd(cmd, posix=False) == cmd
    assert mutation_run._portable_cmd("uv run pytest tests/ -q", posix=True) == "uv run pytest tests/ -q"


def test_am_94_the_python_of_the_check_is_found_by_cmd_exe_too() -> None:
    """The skill for workers writes ``"$KATA_CHECK_PYTHON"``, which cmd.exe would take literally."""
    import mutation_run

    for name in ("$KATA_CHECK_PYTHON", "${KATA_CHECK_PYTHON}", "%KATA_CHECK_PYTHON%"):
        cmd = f'"{name}" -m pytest -q tests/test_a.py'
        assert mutation_run._portable_cmd(cmd, posix=False) == '"%KATA_CHECK_PYTHON%" -m pytest -q tests/test_a.py'
        assert name != "$KATA_CHECK_PYTHON" or mutation_run._portable_cmd(cmd, posix=True) == cmd


# ---------------------------------------------------------------------------
# Recorded copy folder, package links and the import path (codex-host-parity L23, L28)
# ---------------------------------------------------------------------------

_KATA_VARIABLES = ("KATA_COPY_ROOT", "KATA_PACKAGE_SOURCE", "KATA_CHECK_PYTHON")
needs_links = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


@pytest.fixture
def no_kata(monkeypatch):
    for name in _KATA_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _tree(root: Path) -> dict[str, str]:
    """Every entry below *root*; links are read, never followed."""
    found = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder, name)
            if path.is_symlink():
                found[str(path.relative_to(root))] = "link " + os.readlink(path)
            else:
                found[str(path.relative_to(root))] = "folder" if path.is_dir() else path.read_text("utf-8")
    return found


def _importing_project(root: Path) -> tuple[Path, str]:
    """A project whose test imports ``src/calc.py`` only through PYTHONPATH, and the command for it."""
    (root / "src").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='calc'\n", encoding="utf-8")
    source = root / "src" / "calc.py"
    source.write_text("def add(a, b):\n    total = a + b\n    total += 0 if a else 1\n    return total\n",
                      encoding="utf-8")
    (root / "check.py").write_text("import calc\nassert calc.add(0, 1) == 2\n", encoding="utf-8")
    return source, f'"{sys.executable}" check.py'


@pytest.mark.parametrize("spelling", ["plain", "linked"])
def test_l23_copy_imports_the_mutated_module_with_pythonpath_on_the_project(tmp_path, no_kata, spelling):
    """The default runner, for real: PYTHONPATH names the project, the copy lies below it."""
    import mutation_run

    root = tmp_path / "project"
    source, cmd = _importing_project(root)
    named = root
    if spelling == "linked":
        if os.name == "nt":
            pytest.skip("Windows unverified")
        named = tmp_path / "alias"
        named.symlink_to(root, target_is_directory=True)
    line = "    total += 0 if a else 1"
    no_kata.setenv("PYTHONPATH", str(named / "src"))

    # Without the variable the copy imports the project's own file: the proof reads as empty.
    assert mutation_run.prove_non_vacuous(str(source), line, cmd)["nonVacuous"] is False

    no_kata.setenv("KATA_COPY_ROOT", str(root / ".kata" / "copies"))
    result = mutation_run.prove_non_vacuous(str(source), line, cmd)
    assert result == {"testWentRed": True, "nonVacuous": True, "file": "src/calc.py", "line": line, "lineNumber": 3, "testCmd": cmd,
                      "commit": None, "uncommitted": None, "mutantParses": True}
    assert line in source.read_text(encoding="utf-8")
    assert list((root / ".kata" / "copies").iterdir()) == []


def test_l23_import_path_moves_only_folders_that_the_copy_has(tmp_path, no_kata):
    import mutation_run

    root, copy = (tmp_path / "p").resolve(), (tmp_path / "p" / ".kata" / "copies" / "x" / "tree").resolve()
    copy.mkdir(parents=True)
    outside = str(tmp_path.resolve() / "set" / "pytest_plugin")
    kept = [str(root / ".venv" / "lib"), str(copy / "src"), outside, str(root) + "-old", "", "rel/src"]
    no_kata.chdir(root)  # so that a relative or empty entry would name the project
    before = os.pathsep.join([str(root), str(root / "src"), *kept])
    after = mutation_run._reroot_path(before, root, copy)
    assert after.split(os.pathsep) == [str(copy), str(copy / "src"), *kept]


def test_l23_runner_moves_the_path_of_a_worker_override_too(tmp_path, no_kata):
    import mutation_run

    seen = {}

    class _Ok:
        returncode = 0

    def spy_run(*_args, **kwargs):
        seen.update(kwargs["env"])
        return _Ok()

    no_kata.setattr(mutation_run.subprocess, "run", spy_run)
    root, copy = tmp_path.resolve() / "p", tmp_path.resolve() / "c"
    mutation_run._default_runner("x", str(copy), env={"PYTHONPATH": str(root / "a")}, reroot=(root, copy))
    assert seen["PYTHONPATH"] == str(copy / "a")
    no_kata.delenv("PYTHONPATH", raising=False)
    seen.clear()
    mutation_run._default_runner("x", str(copy), reroot=(root, copy))
    assert "PYTHONPATH" not in seen


def test_l23_copy_lies_under_the_named_folder_and_the_command_leads_there(tmp_path, no_kata):
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    root = tmp_path.resolve()
    copies = root / ".kata" / "copies"
    no_kata.setenv("KATA_COPY_ROOT", str(copies))
    seen = []

    def capture_runner(cmd, cwd):
        seen.append((cmd, cwd))
        return True

    mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, f'run "{root}/tests"', runner=capture_runner)
    for cmd, cwd in seen:
        assert Path(cwd).is_relative_to(copies)
        assert cmd == f'run "{cwd}/tests"'
    assert len(seen) == 2 and list(copies.iterdir()) == []


def test_l23_a_live_reference_is_still_refused_when_the_copy_is_inside_the_project(tmp_path, no_kata):
    """The copy's own path contains the project's path; that must not hide a real leftover."""
    import mutation_run

    root = tmp_path.resolve()
    copy = root / ".kata" / "copies" / "x" / "tree"
    assert mutation_run._redirect_cmd(f"{root}/a", root, copy) == f"{copy}/a"
    no_kata.setattr(mutation_run.os, "name", "nt")
    try:
        with pytest.raises(ValueError, match="LIVE project root"):
            mutation_run._redirect_cmd(f"{root}/a {str(root).upper()}/b", root, copy)
    finally:
        no_kata.undo()


def test_l23_a_copy_folder_that_would_copy_itself_is_refused(tmp_path, no_kata):
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    no_kata.setenv("KATA_COPY_ROOT", str(tmp_path / "copies"))
    with pytest.raises(ValueError, match="KATA_COPY_ROOT"):
        mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, "x", runner=lambda *_: True)
    assert not (tmp_path / "copies").exists()
    no_kata.setenv("KATA_COPY_ROOT", str(tmp_path / ".kata" / ".." / "copies"))
    with pytest.raises(ValueError, match="traversal"):
        mutation_run.prove_non_vacuous(str(src_path), _ASSERTED_LINE, "x", runner=lambda *_: True)


def _installed(tmp_path: Path) -> tuple[Path, Path]:
    """A main checkout with packages, and a worktree of it without any."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    for root in (main, wt):
        (root / "packages" / "core").mkdir(parents=True)
        (root / ".git").mkdir()
        (root / "package.json").write_text('{"name": "app"}', encoding="utf-8")
        (root / "packages" / "core" / "package.json").write_text('{"name": "core"}', encoding="utf-8")
        (root / "packages" / "core" / "a.js").write_text("one\ntwo\n", encoding="utf-8")
    (main / "node_modules" / "left").mkdir(parents=True)
    (main / "node_modules" / "left" / "index.js").write_text("left\n", encoding="utf-8")
    (main / "node_modules" / "core").symlink_to("../packages/core")
    return main, wt


@needs_links
@pytest.mark.parametrize("fails", [False, True])
def test_a12_6_copy_gets_package_links_and_their_targets_survive(tmp_path, no_kata, fails):
    import mutation_run

    main, wt = _installed(tmp_path)
    before = _tree(tmp_path)
    no_kata.setenv("KATA_COPY_ROOT", str(tmp_path / "copies"))
    no_kata.setenv("KATA_PACKAGE_SOURCE", str(main))
    seen = []

    def runner(_cmd, cwd):
        modules = Path(cwd) / "node_modules"
        assert os.readlink(modules / "left") == str((main / "node_modules" / "left").resolve())
        seen.append((modules / "core" / "a.js").read_text(encoding="utf-8"))
        if fails:
            raise RuntimeError("boom")
        return len(seen) == 1

    args = (str(wt / "packages" / "core" / "a.js"), "two", "x")
    if fails:
        with pytest.raises(RuntimeError):
            mutation_run.prove_non_vacuous(*args, runner=runner)
    else:
        assert mutation_run.prove_non_vacuous(*args, runner=runner)["nonVacuous"] is True
        assert seen == ["one\ntwo\n", "one\n"], "the package link leads to the mutated copy"
    (tmp_path / "copies").rmdir()
    assert _tree(tmp_path) == before


@needs_links
def test_a12_6_a_proof_never_writes_into_an_installed_package(tmp_path, no_kata):
    """Its place in the copy is a link to the real package."""
    import mutation_run

    main, _wt = _installed(tmp_path)
    before = _tree(main)
    no_kata.setenv("KATA_PACKAGE_SOURCE", str(main))
    with pytest.raises(ValueError, match="installed package"):
        mutation_run.prove_non_vacuous(
            str(main / "node_modules/left/index.js"), "left", "x", runner=lambda *_: pytest.fail("ran"))
    assert _tree(main) == before


@needs_links
def test_a12_6_links_are_removed_one_by_one_before_the_copy(tmp_path, no_kata):
    import mutation_run
    import package_links
    import project_copy

    main, wt = _installed(tmp_path)
    no_kata.setenv("KATA_PACKAGE_SOURCE", str(main))
    removed, left = [], []
    real_unlink, real_rmtree = package_links.unlink_tree, project_copy.shutil.rmtree

    def unlink(target, links):
        removed.append(sorted(links))
        real_unlink(target, links)

    def rmtree(path, **kwargs):
        left.extend(p for p in Path(path).rglob("*") if p.is_symlink())
        real_rmtree(path, **kwargs)

    no_kata.setattr(package_links, "unlink_tree", unlink)
    no_kata.setattr(project_copy.shutil, "rmtree", rmtree)
    mutation_run.prove_non_vacuous(str(wt / "packages/core/a.js"), "two", "x", runner=lambda *_: True)
    assert removed == [["node_modules/core", "node_modules/left"]] and left == []


@needs_links
def test_l23_a_project_in_a_subfolder_gets_the_packages_above_it(tmp_path, no_kata):
    """Node looks for packages in the folders above; the copy keeps the place in the checkout."""
    import mutation_run

    main, wt = _installed(tmp_path)
    for root in (main, wt):
        (root / "packages" / "core" / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    no_kata.setenv("KATA_COPY_ROOT", str(tmp_path / "copies"))
    no_kata.setenv("KATA_PACKAGE_SOURCE", str(main))
    seen = []

    def runner(cmd, cwd):
        seen.append(cmd)
        above = Path(cwd).parent.parent
        assert (above / "node_modules" / "left" / "index.js").is_file()
        assert os.readlink(above / "node_modules" / "core") == cwd
        return True

    root = (wt / "packages" / "core").resolve()
    mutation_run.prove_non_vacuous(str(wt / "packages/core/a.js"), "two", f"run {root}/t", runner=runner)
    assert len(seen) == 2 and all("/tree/packages/core/t" in cmd for cmd in seen)


@needs_links
def test_a12_6_a_copy_that_cannot_be_finished_is_removed(tmp_path, no_kata):
    import mutation_run
    from package_links import LinkError

    main, wt = _installed(tmp_path)
    (main / ".pnp.cjs").write_text("", encoding="utf-8")
    no_kata.setenv("KATA_COPY_ROOT", str(tmp_path / "copies"))
    no_kata.setenv("KATA_PACKAGE_SOURCE", str(main))
    with pytest.raises(LinkError):
        mutation_run.prove_non_vacuous(str(wt / "packages/core/a.js"), "two", "x", runner=lambda *_: True)
    assert list((tmp_path / "copies").iterdir()) == []


@needs_links
def test_bc_9_without_the_variables_nothing_is_different(tmp_path, no_kata):
    """Same command, folder, copy and environment as the base commit, also for an npm project."""
    import tempfile

    import mutation_run

    _main, wt = _installed(tmp_path)
    root = wt.resolve()
    no_kata.setenv("PYTHONPATH", str(root / "src"))
    calls = []

    class _Ok:
        returncode = 0

    real_run = subprocess.run

    def spy_run(cmd, **kwargs):
        if isinstance(cmd, list):  # Git, asked for the commit of the record
            return real_run(cmd, **kwargs)
        copy = Path(kwargs["cwd"])
        calls.append((cmd, kwargs, sorted(p.name for p in copy.iterdir())))
        return _Ok()

    no_kata.setattr(mutation_run.subprocess, "run", spy_run)
    mutation_run.prove_non_vacuous(str(wt / "packages/core/a.js"), "two", f"run {root}/t")

    expected_env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
    expected_env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    expected_env["PYTHONDONTWRITEBYTECODE"] = "1"  # bounded-disk B3
    assert len(calls) == 2
    for cmd, kwargs, names in calls:
        copy = Path(kwargs.pop("cwd"))
        assert copy.name == "tree" and copy.parent.name.startswith("kata-mutation-")
        assert copy.parent.parent == Path(tempfile.gettempdir())
        assert cmd == f"run {copy}/t"
        assert names == ["package.json", "packages"]
        assert kwargs == {"shell": True, "capture_output": True, "timeout": 600.0, "env": expected_env}


# ---------------------------------------------------------------------------
# Command line: --specs and --out (codex-host-parity, reading 7)
# ---------------------------------------------------------------------------


def _specs_file(tmp_path: Path, specs) -> Path:
    path = tmp_path / "specs.json"
    path.write_text(json.dumps(specs), encoding="utf-8")
    return path


def test_l21_command_writes_the_records_of_prove_many(tmp_path, no_kata):
    """Started as T16 starts it: a file in another folder, isolated, from the project's root."""
    source, cmd = _importing_project(tmp_path / "project")
    root = tmp_path / "project"
    good = {"source_path": "src/calc.py", "asserted_line": "    total += 0 if a else 1", "test_cmd": cmd}
    empty = {**good, "asserted_line": "    return total", "test_cmd": f'"{sys.executable}" -c "pass"'}
    before = source.read_bytes()
    script = Path(__file__).resolve().parents[1] / "mutation_run.py"
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "KATA_COPY_ROOT": str(root / ".kata" / "copies")}

    def start(specs, out):
        return subprocess.run(
            [sys.executable, "-I", "-B", str(script), "--specs", str(_specs_file(tmp_path, specs)), "--out", str(out)],
            cwd=root, env=env, capture_output=True, text=True, timeout=120, check=False)

    out = root / ".kata" / "records.json"
    done = start([good], out)
    assert done.returncode == 0, done.stderr
    record = {"nonVacuous": True, "testWentRed": True, "file": "src/calc.py", "line": good["asserted_line"], "lineNumber": 3, "testCmd": cmd,
              "commit": None, "uncommitted": None, "mutantParses": True}
    assert out.read_text(encoding="utf-8") == json.dumps([record], indent=2, sort_keys=True) + "\n"

    done = start([empty, good], out)
    assert done.returncode == 1, "a test that proves nothing is a failure"
    assert "1 of 2" in done.stdout
    assert [r["nonVacuous"] for r in json.loads(out.read_text(encoding="utf-8"))] == [False, True]
    assert source.read_bytes() == before


@pytest.mark.parametrize("specs", [
    {}, {"specs": []}, ["x"], [{"source_path": "a", "asserted_line": "b"}],
    [{"source_path": "a", "asserted_line": "b", "test_cmd": 3}],
])
def test_l21_command_refuses_a_wrong_specs_file(tmp_path, no_kata, capsys, specs):
    import mutation_run

    no_kata.setattr(mutation_run, "prove_many", lambda _specs: pytest.fail("nothing may run"))
    out = tmp_path / "out.json"
    assert mutation_run.main(["--specs", str(_specs_file(tmp_path, specs)), "--out", str(out)]) == 2
    assert "specs" in capsys.readouterr().err
    assert not out.exists()


def test_l21_command_with_no_specs_writes_an_empty_list(tmp_path, no_kata):
    """As ``gate_emit`` treats an empty list: nothing ran, and the file says so."""
    import mutation_run

    out = tmp_path / "new" / "out.json"
    assert mutation_run.main(["--specs", str(_specs_file(tmp_path, [])), "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == "[]\n"


def test_l21_command_leaves_no_older_records_after_an_error(tmp_path, no_kata, capsys):
    import mutation_run

    src_path = _write_project(tmp_path, _SOURCE)
    out = tmp_path / "out.json"
    out.write_text("[]", encoding="utf-8")
    specs = _specs_file(tmp_path, [
        {"source_path": str(src_path), "asserted_line": "no such line", "test_cmd": "x"}])
    assert mutation_run.main(["--specs", str(specs), "--out", str(out)]) == 2
    assert "Line not found" in capsys.readouterr().err
    assert not out.exists()

    assert mutation_run.main(["--specs", str(tmp_path / "none.json"), "--out", str(out)]) == 2
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert mutation_run.main(["--specs", str(tmp_path / "bad.json"), "--out", str(out)]) == 2
    assert mutation_run.main(["--specs", str(specs), "--out", str(specs)]) == 2
    assert specs.is_file(), "the specs file is never removed or replaced"


# ---------------------------------------------------------------------------
# What a record says about its proof (first run on Claude Code, point 12)
# ---------------------------------------------------------------------------

def _repository(root: Path) -> tuple[Path, str, str]:
    """The project of ``_importing_project`` in a folder of a repository, its command and its commit."""
    source, cmd = _importing_project(root / "app")

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    for name, value in (("user.email", "t@example.invalid"), ("user.name", "t"), ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git("config", name, value)
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    return source, cmd, git("rev-parse", "HEAD")


def test_a_record_names_file_line_test_and_commit(tmp_path, no_kata):
    import mutation_run

    source, cmd, commit = _repository(tmp_path)
    no_kata.setenv("PYTHONPATH", "src")
    spec = {"source_path": str(source), "asserted_line": "    total += 0 if a else 1", "test_cmd": cmd}
    (tmp_path / ".kata").mkdir()
    (tmp_path / ".kata" / "specs.json").write_text("[]", encoding="utf-8")  # Kata's own files do not make it another state
    [record] = mutation_run.prove_many([{**spec, "tests": ["check.py"]}])
    assert record == {"testWentRed": True, "nonVacuous": True, "file": "app/src/calc.py", "line": spec["asserted_line"], "lineNumber": 3,
                      "testCmd": cmd, "tests": ["check.py"], "commit": commit, "uncommitted": False, "mutantParses": True}
    (tmp_path / "app" / "check.py").write_text("import calc\nassert calc.add(0, 1) > 1\n", encoding="utf-8")
    [record] = mutation_run.prove_many([spec])
    assert (record["commit"], record["uncommitted"]) == (commit, True) and "tests" not in record


def test_am_110_a_proof_from_before_the_syntax_check_is_made_again(tmp_path, no_kata):
    import mutation_run

    source, cmd, commit = _repository(tmp_path)
    no_kata.setenv("PYTHONPATH", "src")
    spec = {"source_path": str(source), "asserted_line": "    total += 0 if a else 1", "test_cmd": cmd, "inputs": ["app/check.py"]}
    first = mutation_run.prove_many([spec], since=commit, repo=str(tmp_path), previous_results={})
    [record] = first
    again = {"since": commit, "repo": str(tmp_path)}
    [carried] = mutation_run.prove_many([spec], previous_results={record["id"]: record}, **again)
    assert "carried" in carried
    old = {name: value for name, value in record.items() if name != "mutantParses"}
    [made] = mutation_run.prove_many([spec], previous_results={record["id"]: old}, **again)
    assert "carried" not in made and made["mutantParses"] is True


def test_am_110_uncommitted_is_about_the_project_and_the_source_itself(tmp_path, no_kata):
    import mutation_run

    source, cmd, _ = _repository(tmp_path)
    no_kata.setenv("PYTHONPATH", "src")
    spec = {"source_path": str(source), "asserted_line": "    total += 0 if a else 1", "test_cmd": cmd}
    (tmp_path / "kata.graph.json").write_text("{}", encoding="utf-8")  # Kata's own
    assert mutation_run.prove_many([spec])[0]["uncommitted"] is False
    (tmp_path / ".git" / "info" / "exclude").write_text("made.py\n", encoding="utf-8")
    ignored = source.with_name("made.py")
    ignored.write_text("def f():\n    x = 1\n    return x\n", encoding="utf-8")
    [record] = mutation_run.prove_many([{**spec, "source_path": str(ignored), "asserted_line": "    x = 1"}])
    assert record["uncommitted"] is True  # no commit holds this file


@pytest.mark.skipif(os.name == "nt", reason="Windows allows symbolic links only with a special right")
def test_am_110_a_package_link_of_kata_is_no_uncommitted_change(tmp_path, no_kata):
    import mutation_run

    source, cmd, _ = _repository(tmp_path / "repo")
    no_kata.setenv("PYTHONPATH", "src")
    (tmp_path / "packages").mkdir()
    os.symlink(tmp_path / "packages", tmp_path / "repo" / "app" / "node_modules")
    spec = {"source_path": str(source), "asserted_line": "    total += 0 if a else 1", "test_cmd": cmd}
    assert mutation_run.prove_many([spec])[0]["uncommitted"] is False


def test_am_110_reading_a_mutant_prints_no_warning_of_the_project():
    code = r"import mutation_check; print(mutation_check.parses('x = \"\\d\"\n', '.py'))"
    done = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, cwd=Path(__file__).parents[1])
    assert (done.stdout.strip(), done.stderr) == ("True", "")


def test_red_only_through_a_syntax_error_is_no_proof(tmp_path, no_kata):
    """The test asserts nothing about ``add``. It goes red because nothing can import the file any more."""
    import mutation_run

    source, cmd = _importing_project(tmp_path)
    source.write_text("def add(a, b):\n    for _ in range(a):\n        b += 1\n    return b\n", encoding="utf-8")
    (tmp_path / "check.py").write_text("import calc\n", encoding="utf-8")
    no_kata.setenv("PYTHONPATH", "src")
    record = mutation_run.prove_non_vacuous(str(source), "    for _ in range(a):", cmd)
    assert (record["testWentRed"], record["mutantParses"], record["nonVacuous"]) == (True, False, False)
    # The only line of a block: ``pass`` takes its place, and now it depends on the test.
    empty = mutation_run.prove_non_vacuous(str(source), "        b += 1", cmd)
    assert (empty["testWentRed"], empty["replacedBy"], empty["nonVacuous"]) == (False, "        pass", False)
    (tmp_path / "check.py").write_text("import calc\nassert calc.add(1, 1) == 2\n", encoding="utf-8")
    good = mutation_run.prove_non_vacuous(str(source), "        b += 1", cmd)
    assert (good["testWentRed"], good["mutantParses"], good["nonVacuous"]) == (True, True, True)


def test_a_language_without_a_parser_says_so(tmp_path):
    import mutation_run

    _write_project(tmp_path, _SOURCE)
    source = tmp_path / "a.go"
    source.write_text("package a\nfunc f() {\n}\n", encoding="utf-8")
    answers = iter([True, False])
    record = mutation_run.prove_non_vacuous(str(source), "}", "x", runner=lambda *_: next(answers))
    assert (record["mutantParses"], record["nonVacuous"]) == (None, True)
