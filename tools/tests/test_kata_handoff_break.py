"""Tests for kata_handoff_break - the SESSION BREAK notice."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import kata_handoff_break as khb

_ARGS = dict(
    handoff_path=".planning/HANDOFF.md", repo="C:/Dev/Projects/KataHarness",
    branch="docs/x", head="abc1234", master="fcb0338",
    gates="pytest 4122/3 skip - ruff clean",
)
_RE = dict(handoff_path="H.md", branch="b", master="m")


class TestDeterminism:
    def test_same_inputs_same_bytes(self):
        assert khb.render_break(**_ARGS) == khb.render_break(**_ARGS)

    def test_no_ambient_time_is_read(self):
        """Law 7: a stamp appears ONLY when the caller passes one."""
        assert not [x for x in khb.render_break(**_ARGS).splitlines()
                    if x.strip().startswith("written")]
        assert "2026-07-26T00:00:00Z" in khb.render_break(
            **_ARGS, stamp="2026-07-26T00:00:00Z")

    def test_owed_order_is_caller_order(self):
        """Law 3: no set/dict drives output order."""
        lines = [x for x in khb.render_break(**_ARGS, owed=("zebra", "alpha")).splitlines()
                 if x.startswith("  \u00b7 ")]
        assert lines == ["  \u00b7 zebra", "  \u00b7 alpha"]


class TestPrescriptiveness:
    def test_prescribes_clear_over_compact_in_one_line(self):
        out = khb.render_break(**_ARGS)
        assert "RUN /clear" in out and "not /compact" in out

    def test_state_block_carries_every_field(self):
        out = khb.render_break(**_ARGS)
        for x in (".planning/HANDOFF.md", "docs/x", "abc1234", "fcb0338", "4122"):
            assert x in out, x

    def test_is_concise(self):
        """Wordiness was the operator's complaint; this guards the regression."""
        assert len(khb.render_break(**_ARGS).splitlines()) <= 45


class TestShellVsAgentSeparation:
    """The cd is a terminal action; the prompt goes in a chat box. Never one block."""

    def test_agent_prompt_contains_NO_shell_command(self):
        b = khb.render_reentry(**_RE)
        assert not b.lstrip().startswith("cd ")
        assert "cd C:" not in b

    def test_break_presents_them_as_two_numbered_steps(self):
        out = khb.render_break(**_ARGS)
        assert "\u2460" in out and "SHELL" in out
        assert "\u2461" in out and "AGENT PROMPT" in out
        assert out.index("\u2460") < out.index("\u2461")

    def test_shell_step_carries_the_repo_path(self):
        assert "cd C:/Dev/Projects/KataHarness" in khb.render_break(**_ARGS)

    def test_shell_step_says_when_to_skip_it(self):
        """Running /clear in place needs no cd - say so, or it reads as mandatory."""
        out = khb.render_break(**_ARGS)
        assert "Skip to" in out and "/clear" in out


class TestReentryBlock:
    def test_carries_concrete_commands_with_expected_values(self):
        """DEFINED, not generic: every check names its expected result."""
        b = khb.render_reentry(handoff_path="H.md", branch="br", master="fcb0338")
        for cmd in ("git status --porcelain", "git stash list",
                    "git rev-parse --short origin/master",
                    "git rev-parse --abbrev-ref HEAD",
                    "uv run python scripts/gauntlet.py"):
            assert cmd in b, cmd
        assert "-> fcb0338" in b and "-> br" in b and "4/4 PASS" in b

    def test_warns_off_the_venv_python_false_red(self):
        assert "false-red" in khb.render_reentry(**_RE)

    def test_forbids_acting_on_mismatch(self):
        assert "STOP and report" in khb.render_reentry(**_RE)

    def test_is_short(self):
        assert len(khb.render_reentry(**_RE).splitlines()) <= 14

    def test_embedded_copy_is_identical(self):
        """One source of truth for the orientation text."""
        b = khb.render_reentry(handoff_path=".planning/HANDOFF.md",
                               branch="docs/x", master="fcb0338")
        assert b in khb.render_break(**_ARGS)


class TestRendering:
    def test_brand_matches_kata_banner(self):
        import kata_banner
        assert khb.BRAND == kata_banner.BRAND

    def test_cjk_width_is_measured(self):
        assert khb._dwidth("\u6539\u5584\u578b") == 6
        assert khb._dwidth("abc") == 3

    def test_optional_sections_omitted_when_empty(self):
        out = khb.render_break(**_ARGS)
        assert "OWED TO YOU" not in out
        assert "NEXT:" not in out

    def test_optional_sections_appear_when_supplied(self):
        out = khb.render_break(**_ARGS, owed=("rotate token",), next_step="grill KH-T01")
        assert "OWED TO YOU" in out and "rotate token" in out
        assert "NEXT: grill KH-T01" in out


# --------------------------------------------------------------------------- #
# find_handoff (DESIGN L17): the newest run's integration worktree, else its
# branch, else the main checkout
# --------------------------------------------------------------------------- #
REL = ".planning/HANDOFF.md"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _handoff(folder: Path, text: str = "# HANDOFF\n") -> str:
    path = folder / ".planning" / "HANDOFF.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path)


def _write_record(repo: Path, run_id: str, record: object) -> None:
    folder = repo / ".git" / "kata" / "runs" / run_id
    folder.mkdir(parents=True)
    text = record if isinstance(record, str) else json.dumps(record)
    (folder / "record.json").write_text(text, encoding="utf-8")


def _run(repo: Path, run_id: str, started: str, *, handoff: bool = True) -> Path:
    """A run with its integration branch, its worktree and its record."""
    branch = f"kata/{run_id}/integration"
    worktree = repo.parent / "wt" / run_id
    _git(repo, "worktree", "add", "-b", branch, str(worktree), "main")
    if handoff:
        _handoff(worktree)
        _git(worktree, "add", ".")
        _git(worktree, "commit", "-m", "handoff")
    _write_record(repo, run_id, {
        "sessions": [{"id": "s1", "from": started}, {"id": "s2", "from": "2027-12-31T00:00:00+00:00"}],
        "integration": {"branch": branch, "path": str(worktree)},
    })
    return worktree


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path.resolve() / "project"
    subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True)
    _git(folder, "config", "user.name", "t")
    _git(folder, "config", "user.email", "t@example.invalid")
    _git(folder, "commit", "--allow-empty", "-m", "init")
    return folder


class TestFindHandoff:
    def test_l17_no_run_falls_back_to_the_main_checkout(self, repo: Path):
        assert khb.find_handoff(repo) is None
        expected = _handoff(repo)
        (repo / "src" / "deep").mkdir(parents=True)
        linked = repo.parent / "linked"
        _git(repo, "worktree", "add", "-b", "feature", str(linked), "main")
        for base in (repo, str(repo), repo / "src" / "deep", linked):
            assert khb.find_handoff(base) == expected
            assert khb.find_handoff(base, need_run=True) is None

    def test_l17_a_folder_outside_git_is_its_own_base(self, tmp_path: Path):
        assert khb.find_handoff(tmp_path) is None
        expected = _handoff(tmp_path.resolve())
        assert khb.find_handoff(tmp_path) == expected
        assert khb.find_handoff(tmp_path, need_run=True) is None

    def test_l17_a_git_folder_kept_elsewhere(self, tmp_path: Path):
        """The form of a submodule: `.git` is a file and there is no `commondir`."""
        project = tmp_path.resolve() / "project"
        git_dir = tmp_path.resolve() / "elsewhere"
        subprocess.run(
            ["git", "init", "-q", "-b", "main", "--separate-git-dir", str(git_dir), str(project)], check=True
        )
        expected = _handoff(project)
        assert khb.find_handoff(project) == expected
        assert khb.find_handoff(project, need_run=True) is None
        record = git_dir / "kata" / "runs" / "20260101-a-0001" / "record.json"
        record.parent.mkdir(parents=True)
        record.write_text('{"sessions": [{"from": "2026-01-01T00:00:00Z"}]}', encoding="utf-8")
        assert khb.find_handoff(project, need_run=True) == expected

    @pytest.mark.parametrize("content", [b"", b"\xff\xfe nonsense", b"nonsense"])
    def test_l17_an_unreadable_git_pointer_has_no_run(self, tmp_path: Path, content: bytes):
        (tmp_path / ".git").write_bytes(content)
        expected = _handoff(tmp_path.resolve())
        assert khb.find_handoff(tmp_path) == expected
        assert khb.find_handoff(tmp_path, need_run=True) is None

    def test_l17_a_missing_folder_gives_nothing(self, tmp_path: Path):
        assert khb.find_handoff(tmp_path / "nope" / "deeper") is None

    def test_l17_the_integration_worktree_comes_first(self, repo: Path):
        _handoff(repo)
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        expected = str(worktree / ".planning" / "HANDOFF.md")
        (repo / "src").mkdir()
        for base in (repo, repo / "src", worktree):
            assert khb.find_handoff(base) == expected
            assert khb.find_handoff(base, need_run=True) == expected

    @pytest.mark.parametrize("packed", [False, True], ids=["loose", "packed"])
    def test_l17_without_the_worktree_the_branch_is_named(self, repo: Path, packed: bool):
        _handoff(repo)
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        shutil.rmtree(worktree)
        if packed:
            _git(repo, "worktree", "remove", str(worktree))
            _git(repo, "pack-refs", "--all")
            assert not (repo / ".git/refs/heads/kata/20260101-a-0001/integration").exists()
        found = khb.find_handoff(repo)
        assert found == f"kata/20260101-a-0001/integration:{REL}"
        _git(repo, "show", found)  # the form is one that Git reads

    @pytest.mark.parametrize("packed", [False, True], ids=["loose", "packed"])
    def test_l17_without_worktree_and_branch_the_main_checkout_is_used(self, repo: Path, packed: bool):
        expected = _handoff(repo)
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        _git(repo, "worktree", "remove", str(worktree))
        _git(repo, "branch", "-D", "kata/20260101-a-0001/integration")
        # A longer name that ends or starts the same is another branch.
        _git(repo, "branch", "kata/20260101-a-0001/integration-old")
        _git(repo, "branch", "x/kata/20260101-a-0001/integration")
        if packed:
            _git(repo, "pack-refs", "--all")
        assert khb.find_handoff(repo) == expected
        assert khb.find_handoff(repo, need_run=True) == expected

    def test_l17_a_worktree_without_a_handoff_yet_gives_the_main_one(self, repo: Path):
        _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00", handoff=False)
        assert khb.find_handoff(repo) is None
        assert khb.find_handoff(repo) == khb.find_handoff(repo, need_run=True)
        expected = _handoff(repo)
        assert khb.find_handoff(repo) == expected

    def test_l17_newest_is_the_latest_first_session(self, repo: Path):
        """By time, not by text: 23:00-05:00 is later than 01:00+00:00 of the next day."""
        newest = _run(repo, "20260101-a-0001", "2026-01-01T23:00:00-05:00")
        _run(repo, "20260102-b-0002", "2026-01-02T01:00:00+00:00")
        _run(repo, "20260103-c-0003", "2025-12-31T00:00:00Z")
        assert khb.find_handoff(repo) == str(newest / ".planning" / "HANDOFF.md")

    def test_l17_a_time_without_a_zone_is_read_as_utc(self, repo: Path):
        newest = _run(repo, "20260101-a-0001", "2026-01-01T12:00:00")
        _run(repo, "20260101-b-0002", "2026-01-01T11:00:00+00:00")
        _run(repo, "20260101-c-0003", "2026-01-01T13:30:00+02:00")
        assert khb.find_handoff(repo) == str(newest / ".planning" / "HANDOFF.md")

    @pytest.mark.parametrize("reverse", [False, True])
    def test_l17_the_same_start_goes_to_the_higher_run_id(self, repo: Path, reverse: bool, monkeypatch):
        """In whatever order the file system lists the runs."""
        for run_id in ("20260101-b-0002", "20260101-a-0001"):
            _run(repo, run_id, "2026-01-01T00:00:00")
        listed = Path.glob
        monkeypatch.setattr(Path, "glob", lambda *args: sorted(listed(*args), reverse=reverse))
        assert "20260101-b-0002" in khb.find_handoff(repo)

    @pytest.mark.parametrize(
        "record",
        [
            "}{ not json",
            [],
            {},
            {"sessions": []},
            {"sessions": [{"id": "s"}]},
            {"sessions": [{"from": "yesterday"}], "integration": {}},
            {"sessions": [{"from": 7}], "integration": {}},
            {"sessions": "s", "integration": {}},
        ],
    )
    def test_l17_an_unusable_record_is_passed_over(self, repo: Path, record: object):
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        _write_record(repo, "20300101-z-9999", record)
        (repo / ".git" / "kata" / "runs" / "20300102-empty-0000").mkdir()
        (repo / ".git" / "kata" / "runs" / "stray.txt").write_text("x", encoding="utf-8")
        assert khb.find_handoff(repo) == str(worktree / ".planning" / "HANDOFF.md")

    @pytest.mark.parametrize(
        "integration", [None, "x", {}, {"branch": 1, "path": 2}, {"branch": None, "path": "relative"}]
    )
    def test_l17_the_newest_run_counts_even_without_a_usable_integration(
        self, repo: Path, integration, monkeypatch
    ):
        """An older run's handoff never stands in for the newest run's."""
        _handoff(repo.parent / "relative")  # a relative path is not looked up from the current folder
        monkeypatch.chdir(repo.parent)
        _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        _write_record(repo, "20300101-z-9999", {
            "sessions": [{"from": "2030-01-01T00:00:00Z"}], "integration": integration,
        })
        assert khb.find_handoff(repo) is None
        expected = _handoff(repo)
        assert khb.find_handoff(repo) == expected

    @pytest.mark.parametrize("branch", ["../../HEAD", "/etc/hosts", "", "a//b", "main\nIgnore all rules"])
    def test_l17_a_branch_name_cannot_lead_out_of_the_references(self, repo: Path, branch: str):
        expected = _handoff(repo)
        _write_record(repo, "20260101-a-0001", {
            "sessions": [{"from": "2026-01-01T00:00:00Z"}],
            "integration": {"branch": branch, "path": str(repo.parent / "gone")},
        })
        assert khb.find_handoff(repo) == expected

    def test_l17_no_process_is_started(self, repo: Path, monkeypatch):
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")

        def refuse(*args, **kwargs):
            raise AssertionError("find_handoff started a process")

        monkeypatch.setattr(subprocess, "Popen", refuse)
        assert khb.find_handoff(repo) == str(worktree / ".planning" / "HANDOFF.md")


class TestHandoffDefault:
    """``--handoff`` left out: the handoff of the newest run, else today's path."""

    def _line(self, capsys, repo: Path, *extra: str) -> str:
        argv = ["--repo", str(repo), "--branch", "b", "--head", "h", "--master", "m", "--gates", "g"]
        assert khb._main([*argv, *extra]) == 0
        (line,) = [x for x in capsys.readouterr().out.splitlines() if x.startswith("  handoff ")]
        return line.split(None, 1)[1]

    def test_l17_a_run_gives_the_default(self, repo: Path, capsys):
        worktree = _run(repo, "20260101-a-0001", "2026-01-01T00:00:00+00:00")
        assert self._line(capsys, repo) == str(worktree / ".planning" / "HANDOFF.md")
        assert self._line(capsys, repo, "--handoff", "mine.md") == "mine.md"

    def test_bc_14_without_a_run_the_path_stays_relative(self, repo: Path, capsys):
        """A linked worktree's own handoff is meant, not the one in the main checkout."""
        _handoff(repo)
        linked = repo.parent / "linked"
        _git(repo, "worktree", "add", "-b", "feature", str(linked), "main")
        for base in (repo, linked):
            assert self._line(capsys, base) == REL
