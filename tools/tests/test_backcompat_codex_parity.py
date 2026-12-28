"""Backward compatibility of the Codex host parity change (DESIGN section 5).

The golden files in ``fixtures/codex_parity/`` were recorded from the code of the base commit
``b09dd90`` before any other edit. A failure here means that existing behaviour changed. Do not
record them again to make a test pass.

- BC-1: ``gate_emit`` writes the same bytes when no runners are declared.
- BC-2: the graph of a Python tree is the same file.
- BC-3: Python contract hashes are the same.
- BC-4: ``kata_install._link_or_copy`` is the same code.
- BC-7: hook settings rendered for Windows are the same bytes.
- BC-14: the session-start hook and the session break print the same without a run record.
- BC-15: no TypeScript or JavaScript is tracked outside the test fixtures.
"""

from __future__ import annotations

import hashlib
import inspect
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

import contract_edges  # noqa: E402
import gate_emit  # noqa: E402
import graph_gen  # noqa: E402
import kata_handoff_break  # noqa: E402
import kata_host_settings  # noqa: E402
import kata_install  # noqa: E402

REPO_ROOT = TOOLS.parent
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "codex_parity"
SESSIONSTART = REPO_ROOT / "adapters" / "claude" / "hooks" / "kata-sessionstart.py"
BASE_COMMIT = "b09dd90"
FIXED_TIME = "2026-01-02T03:04:05+00:00"


def _golden_text(name: str) -> str:
    return (GOLDEN / name).read_bytes().decode("utf-8")


def _written(path: Path) -> str:
    """The file's text; only the system's own line ending is normalised."""
    return path.read_bytes().decode("utf-8").replace(os.linesep, "\n")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _git(*args: str) -> bytes:
    done = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, check=False)
    assert done.returncode == 0, (
        f"git {' '.join(args)} failed (a shallow clone does not have the base commit): "
        f"{done.stderr.decode('utf-8', 'replace')}"
    )
    return done.stdout


# --------------------------------------------------------------------------- #
# BC-1: gate artifacts
# --------------------------------------------------------------------------- #

#: Name of the case -> output of the gate, exit code, changed files, mutation records.
GATE_CASES: dict[str, tuple[str, int, list[str], list[dict] | None]] = {
    "failing": (
        "FAILED tests/test_a.py::test_x - assert 1 == 2\n40 passed, 2 failed, 1 skipped in 3.14s",
        1,
        ["tools/a.py", "docs/outside.md"],
        [{"testWentRed": True, "nonVacuous": True}, {"testWentRed": False, "nonVacuous": False}],
    ),
    "passing": ("72 passed in 0.53s", 0, ["tools/a.py"], []),
    "no-counts": ("build finished, caf\u00e9", 0, [], None),
}


def gate_files(case: str, out: Path) -> dict[str, str]:
    """Emit the artifacts of *case* into *out*; return ``{file name: text}``."""
    output, exit_code, changed, mutations = GATE_CASES[case]
    with (
        patch("footprint.changed_since", return_value=changed),
        patch("footprint.diff_stat", return_value=" tools/a.py | 2 +-\n"),
    ):
        gate_emit.emit_gate_artifacts(
            gate_name="smoke",
            command="uv run pytest -q",
            footprint=["tools/"],
            baseline_sha="a" * 40,
            result_sha="b" * 40,
            out_dir=out,
            mutation_records=mutations,
            runner=lambda command: (output, exit_code),
            utc=FIXED_TIME,
        )
    return {p.name: _written(p) for p in sorted(out.iterdir())}


@pytest.mark.parametrize("case", sorted(GATE_CASES))
def test_bc_1_gate_artifacts_are_unchanged(case: str, tmp_path: Path) -> None:
    assert gate_files(case, tmp_path / "out") == json.loads(_golden_text("gate_artifacts.json"))[case]


# --------------------------------------------------------------------------- #
# BC-2: code map
# --------------------------------------------------------------------------- #
def graph_digests(work: Path) -> dict:
    """Digests of the graph of ``tools/`` as it was in the base commit."""
    archive = _git("-c", "core.autocrlf=false", "archive", "--format=tar", BASE_COMMIT, "tools")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(work, filter="data")
    graph = graph_gen.build_graph(work, generated_at=FIXED_TIME)
    return {
        "commit": BASE_COMMIT,
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "nodeIds": _sha256("\n".join(n["id"] for n in graph["nodes"])),
        "edgesDigest": _sha256(json.dumps(graph["edges"])),
        "metaKeys": sorted(graph["meta"]),
        "graph": _sha256(json.dumps(graph, indent=2)),
    }


def test_bc_2_python_graph_is_unchanged(tmp_path: Path) -> None:
    assert graph_digests(tmp_path) == json.loads(_golden_text("graph.json"))


# --------------------------------------------------------------------------- #
# BC-3: Python contract hashes
# --------------------------------------------------------------------------- #
def test_bc_3_python_contract_hashes_are_unchanged(tmp_path: Path) -> None:
    """Every contract folder that the existing contract tests hash, with its hash at the base."""
    contracts = json.loads(_golden_text("contract_hashes.json"))
    assert len(contracts) > 20
    now = []
    for number, contract in enumerate(contracts):
        folder = tmp_path / str(number)
        for rel, source in contract["files"].items():
            target = folder / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.encode("utf-8"))
        now.append({"files": contract["files"], "hash": contract_edges.surface_hash(folder)})
    assert now == contracts


# --------------------------------------------------------------------------- #
# BC-4: the installer's link function
# --------------------------------------------------------------------------- #
def link_or_copy_digest() -> str:
    return _sha256(inspect.getsource(kata_install._link_or_copy)) + "\n"


def test_bc_4_link_or_copy_is_unchanged() -> None:
    assert link_or_copy_digest() == _golden_text("link_or_copy.sha256")


# --------------------------------------------------------------------------- #
# BC-7: hook settings on Windows
# --------------------------------------------------------------------------- #
def windows_settings(host: Path, **options) -> str:
    """The settings file written for an empty host folder, with the home folder as ``<home>``."""
    kata_host_settings.apply_hooks_change(REPO_ROOT, host_dir=host, venv_exists=True, **options)
    return _written(host / "settings.json").replace(REPO_ROOT.resolve().as_posix(), "<home>")


def test_bc_7_windows_hook_settings_are_unchanged(tmp_path: Path) -> None:
    assert windows_settings(tmp_path / "host", os_name="nt") == _golden_text("windows_settings.json")


# --------------------------------------------------------------------------- #
# BC-14: hook output without a run record
# --------------------------------------------------------------------------- #
def session_start_output(folder: Path, source: str, *, handoff: bool) -> str:
    if handoff:
        (folder / ".planning").mkdir(parents=True)
        (folder / ".planning" / "HANDOFF.md").write_text("# HANDOFF\n", encoding="utf-8")
    payload = {"hook_event_name": "SessionStart", "source": source, "cwd": str(folder), "session_id": "s"}
    done = subprocess.run(
        [sys.executable, str(SESSIONSTART)], input=json.dumps(payload).encode(), capture_output=True, timeout=60
    )
    assert (done.returncode, done.stderr) == (0, b"")
    return done.stdout.decode("utf-8").replace(os.linesep, "\n")


#: Name of the case -> SessionStart source, handoff present.
SESSION_CASES = {"compact": ("compact", True), "no-handoff": ("resume", False), "startup": ("startup", True)}


@pytest.mark.parametrize("repository", [False, True], ids=["plain-folder", "repository"])
@pytest.mark.parametrize("case", sorted(SESSION_CASES))
def test_bc_14_session_start_output_is_unchanged(case: str, repository: bool, tmp_path: Path) -> None:
    source, handoff = SESSION_CASES[case]
    if repository:
        subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "kata.config").write_text("{}\n", encoding="utf-8")  # a project without Kata hears nothing since AM-87
    expected = json.loads(_golden_text("session_start.json"))[case]
    assert session_start_output(tmp_path, source, handoff=handoff) == expected


def session_break_output(capsys) -> str:
    argv = ["--repo", "/no/such/repo", "--branch", "docs/x", "--head", "abc1234", "--master", "fcb0338"]
    assert kata_handoff_break._main([*argv, "--gates", "72 passed"]) == 0
    return capsys.readouterr().out


def test_bc_14_session_break_is_unchanged(capsys) -> None:
    assert session_break_output(capsys) == _golden_text("session_break.txt")


# --------------------------------------------------------------------------- #
# BC-15: Kata's own code stays Python
# --------------------------------------------------------------------------- #

#: Files that may break the rule. It is empty on purpose.
NOT_PYTHON_EXCEPTIONS: tuple[str, ...] = ()


def not_python(tracked: list[str]) -> list[str]:
    return [
        rel
        for rel in tracked
        if (rel.endswith((".ts", ".tsx", ".js")) or rel.split("/")[-1] == "package.json")
        and not rel.startswith("tools/tests/fixtures/")
        and rel not in NOT_PYTHON_EXCEPTIONS
    ]


def test_bc_15_no_tracked_typescript_or_javascript() -> None:
    tracked = _git("ls-files", "-z").decode("utf-8").split("\0")
    assert "AGENTS.md" in tracked
    assert not_python(tracked) == []


def test_bc_15_the_rule_finds_each_form() -> None:
    bad = ["tools/a.ts", "adapters/b.tsx", "c.js", "package.json", "docs/package.json"]
    good = ["tools/tests/fixtures/ts/a.ts", "tools/tests/fixtures/ts/package.json", "tools/a.py", "a.json"]
    assert not_python(sorted(bad + good)) == sorted(bad)
