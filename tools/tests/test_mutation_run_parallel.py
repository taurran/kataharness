"""Tests for the delta-gate additions to tools/mutation_run.py.

- ``prove_many(workers=N)`` returns the SAME verdicts, in the SAME order, as serial
- per-worker env overrides reach the runner; concurrent runs never share a slot
- env overrides are path-redirected into the sandbox (never the live tree) and
  cannot re-enable the stripped determinism knobs
- ``solo`` specs run after the parallel batch, alone
- ``since=`` carries unchanged planted breaks with their previous verdict + diff
  evidence, and re-runs new entries and changed targets
- default behaviour (no new args) is byte-identical to before
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

import pytest

import mutation_run

_LINES = ["    return 1", "    return 2", "    return 3", "    return 4"]


def _project(tmp_path: Path) -> list[Path]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='s'\n", encoding="utf-8")
    paths = []
    for i, line in enumerate(_LINES):
        p = tmp_path / f"m{i}.py"
        p.write_text(f"def f():\n{line}\n", encoding="utf-8")
        paths.append(p)
    return paths


def _specs(paths: list[Path]) -> list[dict]:
    return [
        {"source_path": str(p), "asserted_line": line, "test_cmd": "dummy"}
        for p, line in zip(paths, _LINES)
    ]


def _verdict_runner(cmd: str, cwd: str, **_kw) -> bool:
    """Deterministic fake: m0/m2 bite (mutated run fails), m1/m3 are vacuous."""
    root = Path(cwd)
    for i, line in enumerate(_LINES):
        text = (root / f"m{i}.py").read_text(encoding="utf-8")
        if line not in text:          # this sandbox is the mutated pass for m{i}
            return i % 2 == 1         # m1/m3 still pass ⇒ vacuous
    return True                       # baseline passes


def test_parallel_matches_serial(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))

    serial = mutation_run.prove_many(specs, runner=_verdict_runner)
    parallel = mutation_run.prove_many(specs, runner=_verdict_runner, workers=3)

    assert parallel == serial
    assert [r["nonVacuous"] for r in serial] == [True, False, True, False]


def test_default_call_is_unchanged(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))
    out = mutation_run.prove_many(specs, runner=lambda cmd, cwd: True)
    assert [{key: r[key] for key in ("testWentRed", "nonVacuous")} for r in out] == [{"testWentRed": False, "nonVacuous": False}] * 4
    assert [(r["file"], r["line"], r["testCmd"]) for r in out] == [(f"m{i}.py", line, "dummy") for i, line in enumerate(_LINES)]
    assert not any({"id", "carried", "baselinePassed", "tests"} & set(r) for r in out)


def test_worker_env_applied_and_slots_never_shared(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))
    lock = threading.Lock()
    in_use: set[str] = set()
    seen: list[str] = []
    clashes: list[str] = []

    def runner(cmd: str, cwd: str, *, env: dict[str, str]) -> bool:
        slot = env["CARGO_TARGET_DIR"]
        with lock:
            if slot in in_use:
                clashes.append(slot)
            in_use.add(slot)
            seen.append(slot)
        time.sleep(0.02)
        with lock:
            in_use.discard(slot)
        return True

    envs = [{"CARGO_TARGET_DIR": f"/cache/w{i}"} for i in range(2)]
    mutation_run.prove_many(specs, runner=runner, workers=2, worker_env=envs)

    assert clashes == []
    assert set(seen) <= {"/cache/w0", "/cache/w1"}
    assert len(seen) == 8  # baseline + mutated per spec


def test_worker_env_length_must_match_workers(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))
    with pytest.raises(ValueError, match="worker_env"):
        mutation_run.prove_many(specs, runner=_verdict_runner, workers=2, worker_env=[{}])


def test_env_override_under_live_root_is_redirected(tmp_path: Path) -> None:
    src = _project(tmp_path)[0]
    got: list[tuple[str, str]] = []

    def runner(cmd: str, cwd: str, *, env: dict[str, str]) -> bool:
        got.append((env["CACHE"], cwd))
        return True

    mutation_run.prove_non_vacuous(
        str(src), _LINES[0], "dummy", runner=runner, env={"CACHE": str(tmp_path / "target")}
    )

    for value, cwd in got:
        assert value == str(Path(cwd) / "target")


@pytest.mark.parametrize("key", ["PYTEST_ADDOPTS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"])
def test_env_override_cannot_reenable_nondeterminism(tmp_path: Path, key: str) -> None:
    src = _project(tmp_path)[0]
    with pytest.raises(ValueError, match=key):
        mutation_run.prove_non_vacuous(
            str(src), _LINES[0], "dummy", runner=_verdict_runner, env={key: "x"}
        )


def test_default_runner_merges_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def fake_run(cmd, **kw):
        captured.update(kw)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mutation_run.subprocess, "run", fake_run)
    assert mutation_run._default_runner("x", "/c", env={"CARGO_TARGET_DIR": "/t"}) is True
    assert captured["env"]["CARGO_TARGET_DIR"] == "/t"
    assert captured["env"]["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"


def test_solo_specs_run_after_batch_and_alone(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))
    specs[1]["solo"] = True
    lock = threading.Lock()
    active = 0
    log: list[tuple[str, int]] = []

    def runner(cmd: str, cwd: str) -> bool:
        nonlocal active
        root = Path(cwd)
        name = "solo" if _LINES[1] not in (root / "m1.py").read_text(encoding="utf-8") else "x"
        with lock:
            active += 1
            log.append((name, active))
        time.sleep(0.02)
        with lock:
            active -= 1
        return True

    out = mutation_run.prove_many(specs, runner=runner, workers=3)

    assert len(out) == 4
    solo_entries = [a for n, a in log if n == "solo"]
    assert solo_entries == [1]                 # the solo mutated pass ran alone
    assert log[-1][0] == "solo"                # and after every batch run


# ---------------------------------------------------------------------------
# since= : delta selection over planted breaks
# ---------------------------------------------------------------------------

def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _init_repo(tmp_path: Path) -> tuple[list[Path], str]:
    paths = _project(tmp_path)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return paths, _git(tmp_path, "rev-parse", "HEAD")


def _with_inputs(specs: list[dict], inputs: list[str]) -> list[dict]:
    return [{**s, "inputs": list(inputs)} for s in specs]


def test_since_carries_unchanged_and_reruns_changed_and_new(tmp_path: Path) -> None:
    paths, base = _init_repo(tmp_path)
    specs = _with_inputs(_specs(paths), ["pyproject.toml"])
    first = mutation_run.prove_many(specs, runner=_verdict_runner, since=base, repo=str(tmp_path))
    assert all("carried" not in r for r in first)  # nothing previous ⇒ every entry is new
    previous = {r["id"]: r for r in first}

    # change m0 only, and add a brand-new planted break on m1 (second line).
    paths[0].write_text("def f():\n    return 1\n# edit\n", encoding="utf-8")
    paths[1].write_text("def f():\n    return 2\n    pass\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "edit m0 m1")
    specs.append({"source_path": str(paths[1]), "asserted_line": "    pass", "test_cmd": "dummy",
                  "inputs": ["pyproject.toml"]})
    calls: list[str] = []

    def counting(cmd: str, cwd: str) -> bool:
        calls.append(cwd)
        return _verdict_runner(cmd, cwd)

    out = mutation_run.prove_many(
        specs, runner=counting, since=base, repo=str(tmp_path), previous_results=previous
    )

    carried = [i for i, r in enumerate(out) if r.get("carried")]
    assert carried == [2, 3]                       # m2, m3 untouched
    assert len(calls) == 2 * 3                     # m0 (changed), m1 + new m1 entry (changed)
    for i in carried:
        assert out[i]["nonVacuous"] == previous[out[i]["id"]]["nonVacuous"]
        assert out[i]["carried"]["base"] == base
        assert out[i]["carried"]["matched"] == []
        assert (out[i]["commit"], out[i]["file"], out[i]["line"]) == (base, f"m{i}.py", _LINES[i])  # where it was proved


def test_since_requires_repo(tmp_path: Path) -> None:
    specs = _specs(_project(tmp_path))
    with pytest.raises(ValueError, match="repo"):
        mutation_run.prove_many(specs, runner=_verdict_runner, since="HEAD")


def test_since_with_bad_base_reruns_everything(tmp_path: Path) -> None:
    paths, _base = _init_repo(tmp_path)
    specs = _specs(paths)
    previous = {r["id"]: r for r in mutation_run.prove_many(
        specs, runner=_verdict_runner, since=_base, repo=str(tmp_path))}
    calls: list[str] = []

    def counting(cmd: str, cwd: str) -> bool:
        calls.append(cwd)
        return True

    out = mutation_run.prove_many(
        specs, runner=counting, since="0" * 40, repo=str(tmp_path), previous_results=previous
    )
    assert not any(r.get("carried") for r in out)
    assert len(calls) == 8


# ---------------------------------------------------------------------------
# Review of #71 (HOLD): every way a stale verdict could be carried must re-run
# ---------------------------------------------------------------------------

def _counting() -> tuple[list[str], object]:
    calls: list[str] = []

    def runner(cmd: str, cwd: str, **_kw) -> bool:
        calls.append(cwd)
        return _verdict_runner(cmd, cwd)

    return calls, runner


def _baseline(tmp_path: Path, inputs: list[str]) -> tuple[list[Path], str, list[dict], dict]:
    paths = _project(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_m.py").write_text("def test_f():\n    assert True\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    base = _git(tmp_path, "rev-parse", "HEAD")
    specs = _with_inputs(_specs(paths), inputs)
    first = mutation_run.prove_many(specs, runner=_verdict_runner, since=base, repo=str(tmp_path))
    return paths, base, specs, {r["id"]: r for r in first}


def test_since_unchanged_with_inputs_carries_all(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert all(r.get("carried") for r in out) and calls == []


def test_since_weakened_test_file_reruns(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    (tmp_path / "tests" / "test_m.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "weaken test")
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8


def test_since_spec_without_inputs_always_reruns(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, [])
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8


def test_since_uncommitted_edit_reruns(tmp_path: Path) -> None:
    paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    paths[0].write_text("def f():\n    return 1\n# dirty\n", encoding="utf-8")  # not committed
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert [i for i, r in enumerate(out) if not r.get("carried")] == [0] and len(calls) == 2


def test_since_untracked_helper_matching_inputs_reruns(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    (tmp_path / "tests" / "helper.py").write_text("X = 1\n", encoding="utf-8")  # untracked
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out)


def test_since_global_input_change_reruns_everything(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    (tmp_path / "pyproject.toml").write_text("[project]\nname='s2'\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "deps")
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous, global_inputs=["pyproject.toml"])
    assert not any(r.get("carried") for r in out) and len(calls) == 8


def test_since_repo_subfolder_fails_closed(tmp_path: Path) -> None:
    top = tmp_path / "top"
    sub = top / "sub"
    sub.mkdir(parents=True)
    paths = _project(sub)
    _git(top, "init", "-q")
    _git(top, "config", "user.email", "t@example.invalid")
    _git(top, "config", "user.name", "t")
    _git(top, "config", "commit.gpgsign", "false")
    _git(top, "add", "-A")
    _git(top, "commit", "-q", "-m", "base")
    base = _git(top, "rev-parse", "HEAD")
    specs = _with_inputs(_specs(paths), ["sub/pyproject.toml"])
    previous = {r["id"]: r for r in mutation_run.prove_many(
        specs, runner=_verdict_runner, since=base, repo=str(sub))}
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(sub),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8


@pytest.mark.parametrize("pattern", ["tests\test_m.py", "./tests/test_m.py"])
def test_since_pattern_spellings_normalized(tmp_path: Path, pattern: str) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, [pattern])
    (tmp_path / "tests" / "test_m.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "weaken test")
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out)


def test_since_pattern_matching_nothing_fails_closed(tmp_path: Path) -> None:
    _paths, base, specs, previous = _baseline(tmp_path, ["no/such/dir/"])
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8


def test_pinned_env_key_is_case_insensitive(tmp_path: Path) -> None:
    paths = _project(tmp_path)
    with pytest.raises(ValueError, match="pinned"):
        mutation_run.prove_non_vacuous(
            str(paths[0]), _LINES[0], "dummy", runner=_verdict_runner,
            env={"pytest_addopts": "-p randomly"},
        )


def test_spec_id_changes_with_inputs_and_root(tmp_path: Path) -> None:
    spec = {"source_path": str(tmp_path / "m0.py"), "asserted_line": "x", "test_cmd": "c"}
    base_id = mutation_run.mutation_spec_id(spec, tmp_path)
    assert mutation_run.mutation_spec_id({**spec, "inputs": ["tests/"]}, tmp_path) != base_id
    assert mutation_run.mutation_spec_id({**spec, "project_root": str(tmp_path)}, tmp_path) != base_id


# ---------------------------------------------------------------------------
# Re-check of #71 (SHIP-WITH-FIXES): remaining stale-carry paths
# ---------------------------------------------------------------------------

def test_since_head_not_checked_out_carries_nothing(tmp_path: Path) -> None:
    """MUTATION PROOF: dropping the head == HEAD guard in _delta_plan carries here."""
    paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    (tmp_path / "unrelated.txt").write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", "unrelated.txt")
    _git(tmp_path, "commit", "-qm", "later")             # HEAD moves on; head=base is older
    paths[0].write_text("def f():\n    return 1\n# dirty\n", encoding="utf-8")
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  head=base, previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8


def test_since_skip_worktree_fails_closed(tmp_path: Path) -> None:
    """MUTATION PROOF: dropping _require_honest_index carries a hidden test edit."""
    _paths, base, specs, previous = _baseline(tmp_path, ["tests/"])
    _git(tmp_path, "update-index", "--skip-worktree", "tests/test_m.py")
    (tmp_path / "tests" / "test_m.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    calls, runner = _counting()
    out = mutation_run.prove_many(specs, runner=runner, since=base, repo=str(tmp_path),
                                  previous_results=previous)
    assert not any(r.get("carried") for r in out) and len(calls) == 8
