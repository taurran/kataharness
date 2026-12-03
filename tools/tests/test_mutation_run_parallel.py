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
    assert out == [{"testWentRed": False, "nonVacuous": False}] * 4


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


def test_since_carries_unchanged_and_reruns_changed_and_new(tmp_path: Path) -> None:
    paths, base = _init_repo(tmp_path)
    specs = _specs(paths)
    first = mutation_run.prove_many(specs, runner=_verdict_runner, since=base, repo=str(tmp_path))
    assert all("carried" not in r for r in first)  # nothing previous ⇒ every entry is new
    previous = {r["id"]: r for r in first}

    # change m0 only, and add a brand-new planted break on m1 (second line).
    paths[0].write_text("def f():\n    return 1\n# edit\n", encoding="utf-8")
    paths[1].write_text("def f():\n    return 2\n    pass\n", encoding="utf-8")
    _git(tmp_path, "commit", "-qam", "edit m0 m1")
    specs.append({"source_path": str(paths[1]), "asserted_line": "    pass", "test_cmd": "dummy"})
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
