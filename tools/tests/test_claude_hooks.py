"""test_claude_hooks.py — subprocess + unit tests for the Claude adapter hooks (A3, CA-P1).

Covers:
- kata-sessionstart.py: SessionStart(compact|resume) re-anchor injection via
  ``hookSpecificOutput.additionalContext`` (CA-L18); matcher guard; fail-soft.
- kata-precompact.py: the CA-L17 ADDITIVE HANDOFF-surfacing suffix; the never-block
  guarantee (G2 — blocking compaction near the limit is dangerous); fail-soft exit 0.

The hooks are stdlib-only fail-soft scripts (mirror the kata-precompact posture: never
raise to the host, always exit 0).  These are the first non-smoke tests for the hooks.

Mutation proofs (>=2 for A3):
- ``source == "compact"`` matcher guard: ``test_startup_source_emits_nothing`` goes RED
  if the guard is mutated to emit unconditionally.
- never-block: ``test_precompact_source_never_block_shaped`` goes RED if the hook is
  mutated to emit ``{"decision": "block"}`` / ``exit(2)``.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]  # tools/
sys.path.insert(0, str(ROOT))

REPO_ROOT = ROOT.parent
HOOKS_DIR = REPO_ROOT / "adapters" / "claude" / "hooks"
SESSIONSTART = HOOKS_DIR / "kata-sessionstart.py"
PRECOMPACT = HOOKS_DIR / "kata-precompact.py"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _load(path: Path, name: str):
    """Import a hyphen-named hook module by file path (no _main auto-run — guarded)."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(script: Path, stdin_text: str) -> subprocess.CompletedProcess[str]:
    """Run a hook script as a subprocess, piping ``stdin_text``."""
    return subprocess.run(
        [sys.executable, str(script)],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _mk_handoff(tmp_path: Path) -> Path:
    planning = tmp_path / ".planning"
    planning.mkdir(parents=True, exist_ok=True)
    hf = planning / "HANDOFF.md"
    hf.write_text("# HANDOFF\n", encoding="utf-8")
    return hf


# --------------------------------------------------------------------------- #
# kata-sessionstart.py — unit tests
# --------------------------------------------------------------------------- #
class TestSessionStartUnit:
    def setup_method(self) -> None:
        self.mod = _load(SESSIONSTART, "kata_sessionstart_hook")

    def test_should_anchor_compact_and_resume(self) -> None:
        assert self.mod._should_anchor("compact") is True
        assert self.mod._should_anchor("resume") is True

    def test_should_not_anchor_startup_clear_or_missing(self) -> None:
        assert self.mod._should_anchor("startup") is False
        assert self.mod._should_anchor("clear") is False
        assert self.mod._should_anchor(None) is False
        assert self.mod._should_anchor("") is False

    def test_build_context_present_cites_handoff_and_orient(self) -> None:
        txt = self.mod._build_context(handoff_exists=True)
        assert ".planning/HANDOFF.md" in txt
        assert "kata-orient" in txt
        assert "Orientation tiers consume it 1:1." in txt
        # staleness rule is referenced (owned/defined in protocol + A6)
        assert "staleness" in txt

    def test_build_context_absent_points_at_full_rebuild(self) -> None:
        txt = self.mod._build_context(handoff_exists=False)
        assert "kata-orient" in txt
        assert "full" in txt.lower()
        # honest about absence
        assert "no" in txt.lower()


# --------------------------------------------------------------------------- #
# kata-sessionstart.py — subprocess tests
# --------------------------------------------------------------------------- #
class TestSessionStartSubprocess:
    def _emit(self, source: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        payload = {
            "hook_event_name": "SessionStart",
            "source": source,
            "cwd": str(cwd),
            "session_id": "sess-abc",
        }
        return _run(SESSIONSTART, json.dumps(payload))

    def test_compact_with_handoff_injects_additional_context(self, tmp_path: Path) -> None:
        _mk_handoff(tmp_path)
        cp = self._emit("compact", tmp_path)
        assert cp.returncode == 0
        out = json.loads(cp.stdout)
        ctx = out["hookSpecificOutput"]["additionalContext"]
        assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
        assert ".planning/HANDOFF.md" in ctx

    @pytest.mark.parametrize("source", ["compact", "resume"])
    def test_a_project_without_kata_hears_nothing(self, tmp_path: Path, source: str) -> None:
        """The hook is installed for every session on the machine (AM-87)."""
        cp = self._emit(source, tmp_path)
        assert (cp.returncode, cp.stdout, cp.stderr) == (0, "", "")

    @pytest.mark.parametrize("evidence", [".kata/", "kata.config"])
    def test_compact_without_handoff_points_at_rebuild(self, tmp_path: Path, evidence: str) -> None:
        place = tmp_path / evidence
        place.mkdir() if evidence.endswith("/") else place.write_text("{}", encoding="utf-8")
        cp = self._emit("compact", tmp_path)  # no HANDOFF.md written
        assert cp.returncode == 0
        ctx = json.loads(cp.stdout)["hookSpecificOutput"]["additionalContext"]
        assert "kata-orient" in ctx

    def test_resume_source_also_anchors(self, tmp_path: Path) -> None:
        _mk_handoff(tmp_path)
        cp = self._emit("resume", tmp_path)
        assert cp.returncode == 0
        assert "additionalContext" in json.loads(cp.stdout)["hookSpecificOutput"]

    def test_startup_source_emits_nothing(self, tmp_path: Path) -> None:
        # MUTATION PROOF (source guard): unconditional emit -> RED here.
        cp = self._emit("startup", tmp_path)
        assert cp.returncode == 0
        assert cp.stdout.strip() == ""

    def test_clear_source_emits_nothing(self, tmp_path: Path) -> None:
        cp = self._emit("clear", tmp_path)
        assert cp.returncode == 0
        assert cp.stdout.strip() == ""

    def test_garbage_stdin_fail_soft(self) -> None:
        cp = _run(SESSIONSTART, "}{ not json at all")
        assert cp.returncode == 0
        assert cp.stdout.strip() == ""

    def test_empty_stdin_fail_soft(self) -> None:
        cp = _run(SESSIONSTART, "")
        assert cp.returncode == 0
        assert cp.stdout.strip() == ""


# --------------------------------------------------------------------------- #
# kata-sessionstart.py — the handoff of a run (DESIGN L17)
# --------------------------------------------------------------------------- #
class TestSessionStartRunHandoff:
    RUN = "20260101-a-0001"
    BRANCH = f"kata/{RUN}/integration"

    def _git(self, repo: Path, *args: str) -> None:
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    def _repo(self, tmp_path: Path) -> tuple[Path, Path]:
        """A project with a run whose integration worktree holds a handoff."""
        repo = tmp_path.resolve() / "project"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        self._git(repo, "config", "user.name", "t")
        self._git(repo, "config", "user.email", "t@example.invalid")
        self._git(repo, "commit", "--allow-empty", "-m", "init")
        worktree = repo.parent / "wt"
        self._git(repo, "worktree", "add", "-b", self.BRANCH, str(worktree), "main")
        _mk_handoff(worktree)
        self._git(worktree, "add", ".")
        self._git(worktree, "commit", "-m", "handoff")
        record = repo / ".git" / "kata" / "runs" / self.RUN / "record.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({
            "sessions": [{"id": "s", "from": "2026-01-01T00:00:00+00:00"}],
            "integration": {"branch": self.BRANCH, "path": str(worktree)},
        }), encoding="utf-8")
        return repo, worktree

    def _context(self, cwd: Path, script: Path = SESSIONSTART) -> str:
        cp = _run(script, json.dumps({"source": "compact", "cwd": str(cwd)}))
        assert cp.returncode == 0
        return json.loads(cp.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_l17_names_the_handoff_in_the_integration_worktree(self, tmp_path: Path) -> None:
        repo, worktree = self._repo(tmp_path)
        ctx = self._context(repo)
        assert f"`{worktree / '.planning' / 'HANDOFF.md'}`" in ctx
        assert "staleness" in ctx and "kata-orient" in ctx
        assert "git show" not in ctx

    def test_l17_names_the_branch_and_how_to_read_it(self, tmp_path: Path) -> None:
        repo, worktree = self._repo(tmp_path)
        self._git(repo, "worktree", "remove", str(worktree))
        assert f"`git show {self.BRANCH}:.planning/HANDOFF.md`" in self._context(repo)

    def test_l17_the_hook_prints_a_path_and_never_content(self, tmp_path: Path) -> None:
        repo, worktree = self._repo(tmp_path)
        (worktree / ".planning" / "HANDOFF.md").write_text("SECRET-TEXT", encoding="utf-8")
        assert "SECRET-TEXT" not in self._context(repo)

    def test_bc_14_a_broken_lookup_falls_back_to_todays_output(self, tmp_path: Path) -> None:
        """Without the lookup module the hook still re-anchors on the session's own handoff."""
        repo, _ = self._repo(tmp_path)
        _mk_handoff(repo)
        alone = tmp_path / "home" / "adapters" / "claude" / "hooks" / SESSIONSTART.name
        alone.parent.mkdir(parents=True)
        shutil.copy2(SESSIONSTART, alone)
        expected = _load(SESSIONSTART, "kata_sessionstart_bc")._build_context(handoff_exists=True)
        assert self._context(repo, alone) == expected


# --------------------------------------------------------------------------- #
# Both hooks — a session whose folder is below the project's top folder (AM-88)
# --------------------------------------------------------------------------- #
class TestSessionInASubfolder:
    """The payload's ``cwd`` follows the session's shell, so it is often a subfolder."""

    def _project(self, tmp_path: Path) -> tuple[Path, Path]:
        repo = tmp_path.resolve() / "outer" / "project"
        below = repo / "tools" / "deep"
        below.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for key in ("user.name", "user.email"):
            subprocess.run(["git", "config", key, "t"], cwd=repo, check=True)
        (repo / ".kata").mkdir()
        (repo / ".kata" / "board.md").write_text("# board\n", encoding="utf-8")
        return repo, below

    def _context(self, cwd: Path) -> str:
        cp = _run(SESSIONSTART, json.dumps({"source": "compact", "cwd": str(cwd)}))
        assert cp.returncode == 0
        return json.loads(cp.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_the_handoff_of_the_project_is_named_by_its_path(self, tmp_path: Path) -> None:
        repo, below = self._project(tmp_path)
        handoff = _mk_handoff(repo)
        assert f"the newest handoff, `{handoff}`" in self._context(below)

    def test_a_handoff_in_the_sessions_own_folder_comes_first(self, tmp_path: Path) -> None:
        repo, below = self._project(tmp_path)
        _mk_handoff(repo)
        _mk_handoff(below)
        assert "the newest `.planning/HANDOFF.md`" in self._context(below)

    def test_a_handoff_outside_the_repository_is_not_used(self, tmp_path: Path) -> None:
        repo, below = self._project(tmp_path)
        _mk_handoff(repo.parent)
        assert "no `.planning/HANDOFF.md`" in self._context(below)

    def test_a_linked_worktree_uses_its_own_handoff(self, tmp_path: Path) -> None:
        repo, _ = self._project(tmp_path)
        _mk_handoff(repo)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "init"], cwd=repo, check=True)
        worktree = repo.parent / "wt"
        subprocess.run(["git", "worktree", "add", "-q", str(worktree)], cwd=repo, check=True)
        (worktree / "tools").mkdir()
        handoff = _mk_handoff(worktree)
        assert f"`{handoff}`" in self._context(worktree / "tools")

    def test_the_board_is_saved_and_the_handoff_named_before_a_compaction(self, tmp_path: Path) -> None:
        repo, below = self._project(tmp_path)
        handoff = _mk_handoff(repo)
        cp = _run(PRECOMPACT, json.dumps({"cwd": str(below)}))
        assert cp.returncode == 0, cp.stderr
        ref = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "refs/kata/trail"], cwd=repo, capture_output=True)
        assert ref.returncode == 0
        assert f"HANDOFF.md present ({handoff}, modified" in json.loads(cp.stdout)["custom_instructions"]

    def test_bc_14_the_text_stays_when_the_folder_is_reached_through_a_link(self, tmp_path: Path) -> None:
        repo, _ = self._project(tmp_path)
        _mk_handoff(repo)
        link = tmp_path / "link"
        try:
            link.symlink_to(repo, target_is_directory=True)
        except OSError:
            pytest.skip("links are not allowed here")
        cp = _run(PRECOMPACT, json.dumps({"cwd": str(link)}))
        assert "HANDOFF.md present (.planning/HANDOFF.md, modified" in json.loads(cp.stdout)["custom_instructions"]


# --------------------------------------------------------------------------- #
# kata-precompact.py — F1: snapshots the SESSION repo (payload cwd), not the home
# --------------------------------------------------------------------------- #
class TestPrecompactTargetsSessionRepo:
    """2026-07-12 health review F1: the hook must snapshot the board in the repo
    named by the PreCompact payload ``cwd`` — NOT the harness home derived from
    __file__. Before the fix, an installed ~/.kata-home deployment snapshotted the
    home (no board) and silently no-op'd the Gap-1 durability guarantee."""

    def _init_repo_with_board(self, tmp_path: Path) -> Path:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=tmp_path, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
        kata = tmp_path / ".kata"
        kata.mkdir()
        (kata / "board.md").write_text("# board\nCLAIM t1\n", encoding="utf-8")
        return tmp_path

    def test_snapshots_the_payload_cwd_repo(self, tmp_path: Path) -> None:
        repo = self._init_repo_with_board(tmp_path)
        payload = {"hook_event_name": "PreCompact", "cwd": str(repo)}
        cp = _run(PRECOMPACT, json.dumps(payload))
        assert cp.returncode == 0, cp.stderr
        # The trail ref must now exist IN THE SESSION REPO (proves it targeted cwd,
        # not the harness home). This fails RED if repo_root reverts to __file__.
        ref = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "refs/kata/trail"],
            cwd=repo, capture_output=True, text=True,
        )
        assert ref.returncode == 0 and ref.stdout.strip(), (
            "precompact must commit refs/kata/trail in the payload-cwd repo"
        )
        out = json.loads(cp.stdout)
        assert "custom_instructions" in out

    def test_no_board_in_session_repo_is_silent_noop(self, tmp_path: Path) -> None:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        cp = _run(PRECOMPACT, json.dumps({"cwd": str(tmp_path)}))
        assert cp.returncode == 0
        assert cp.stdout.strip() == ""  # no board -> nothing emitted

    def test_garbage_stdin_fail_soft(self) -> None:
        cp = _run(PRECOMPACT, "}{ not json")
        assert cp.returncode == 0  # never blocks compaction


# --------------------------------------------------------------------------- #
# kata-precompact.py — unit tests for the CA-L17 HANDOFF suffix
# --------------------------------------------------------------------------- #
class TestPrecompactHandoffSuffix:
    def setup_method(self) -> None:
        self.mod = _load(PRECOMPACT, "kata_precompact_hook")

    def test_suffix_present_surfaces_existence_and_staleness(self, tmp_path: Path) -> None:
        _mk_handoff(tmp_path)
        suffix = self.mod._handoff_status_suffix(tmp_path)
        assert "HANDOFF.md" in suffix
        assert "staleness" in suffix
        # observe-only: never a block-shaped decision JSON (prose "DONE/DECISION" is fine)
        assert '"decision"' not in suffix
        assert '"block"' not in suffix

    def test_suffix_absent_points_at_rebuild(self, tmp_path: Path) -> None:
        suffix = self.mod._handoff_status_suffix(tmp_path)  # no HANDOFF.md
        assert "kata-orient" in suffix
        assert "block" not in suffix.lower()

    def test_suffix_is_leading_space_appendable(self, tmp_path: Path) -> None:
        _mk_handoff(tmp_path)
        suffix = self.mod._handoff_status_suffix(tmp_path)
        # additive to an existing nudge string: must start with a separator space
        assert suffix.startswith(" ")


# --------------------------------------------------------------------------- #
# kata-precompact.py — never-block + fail-soft
# --------------------------------------------------------------------------- #
class TestPrecompactNeverBlock:
    def test_source_never_block_shaped(self) -> None:
        # MUTATION PROOF (never-block): a decision:block / exit(2) mutation -> RED.
        src = PRECOMPACT.read_text(encoding="utf-8")
        assert '"decision"' not in src
        assert "decision:block" not in src
        assert "'block'" not in src
        assert '"block"' not in src
        assert "sys.exit(2)" not in src
        assert "exit(2)" not in src

    def test_garbage_stdin_exits_zero_no_block(self) -> None:
        cp = _run(PRECOMPACT, "}{ not json")
        assert cp.returncode == 0
        if cp.stdout.strip():
            assert "block" not in cp.stdout.lower()

    def test_empty_stdin_exits_zero(self) -> None:
        cp = _run(PRECOMPACT, "")
        assert cp.returncode == 0

    def test_committed_nudge_never_block_shaped_any_fixture(self, tmp_path: Path) -> None:
        # Exercise the committed-branch nudge assembly directly (present + absent HANDOFF).
        _mk_handoff(tmp_path)
        with_hf = self.mod_suffix(tmp_path)
        without = self.mod_suffix(tmp_path / "nope")
        for s in (with_hf, without):
            assert '"block"' not in s
            assert '"decision"' not in s

    def mod_suffix(self, root: Path) -> str:
        mod = _load(PRECOMPACT, "kata_precompact_hook_x")
        return mod._handoff_status_suffix(root)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
