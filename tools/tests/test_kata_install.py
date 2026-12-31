"""Tests for kata_install.py — multi-platform install + copy-mode.

The harness home is faked as a tmp tree with a couple of skill dirs, and the host
config dir is a tmp dir — so the install is exercised end-to-end without touching
the real ~/.claude.

Coverage:
- iter_skill_dirs finds skills under skills/ and modules/ (category-nested)
- ensure_plugin_manifest writes a valid .claude-plugin/plugin.json (idempotent)
- claude install flat-links every skill into <host>/skills/<name> + reports them
- claude install is idempotent (re-run replaces, no error, same result)
- kiro is best-effort (flagged) and still links when a host_dir is given
- codex installs from Kata's installed copy only (DESIGN L37): see the last part of this file
- quick is a no-op
- unknown platform returns ok=False with manual steps
- copy_project copies a tree; rejects dest==src; rejects existing dest unless overwrite
- copy_project never shells out to git (it uses shutil only) — smoke: a .git in src
  is copied as data, not invoked
"""

from __future__ import annotations

import importlib
import json
import os
import shlex
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

import codex_app
import install_set
import kata_dispatch
import kata_host_settings
import kata_install as ki
import krun_env


@pytest.fixture(autouse=True)
def user_home(tmp_path, monkeypatch):
    """No test in this file sees the real home folder or the real settings of Codex."""
    home = tmp_path / "user"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in ("CODEX_HOME", "KATA_HOME", "KATA_PARENT_DIR", "KATA_VAULT_DIR"):
        monkeypatch.delenv(name, raising=False)
    assert Path.home() == home
    return home


@pytest.fixture()
def fake_home(tmp_path):
    """A minimal harness home with two category-nested skills + a module skill."""
    home = tmp_path / "KataHarness"
    (home / "skills" / "coordinate" / "kata-bootstrap").mkdir(parents=True)
    (home / "skills" / "coordinate" / "kata-bootstrap" / "SKILL.md").write_text("---\nname: kata-bootstrap\n---\n", encoding="utf-8")
    (home / "skills" / "plan" / "kata-grill-standard").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-grill-standard" / "SKILL.md").write_text("---\nname: kata-grill-standard\n---\n", encoding="utf-8")
    (home / "modules" / "closeout" / "kata-closeout").mkdir(parents=True)
    (home / "modules" / "closeout" / "kata-closeout" / "SKILL.md").write_text("---\nname: kata-closeout\n---\n", encoding="utf-8")
    (home / "README.md").write_text("# KataHarness v0.1.0-alpha.3\n", encoding="utf-8")
    return home


def test_iter_skill_dirs(fake_home):
    names = sorted(p.name for p in ki.iter_skill_dirs(fake_home))
    assert names == ["kata-bootstrap", "kata-closeout", "kata-grill-standard"]


def test_ensure_plugin_manifest(fake_home):
    m = ki.ensure_plugin_manifest(fake_home)
    assert m == fake_home / ".claude-plugin" / "plugin.json"
    data = json.loads(m.read_text(encoding="utf-8"))
    assert data["name"] == "kata"
    assert "version" in data and "description" in data
    # idempotent: second call doesn't error and keeps the file
    again = ki.ensure_plugin_manifest(fake_home)
    assert again == m


def test_claude_install_flat_links(fake_home, tmp_path):
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home, host_dir=host)
    assert res["platform"] == "claude" and res["ok"] is True
    assert sorted(res["linked"]) == ["kata-bootstrap", "kata-closeout", "kata-grill-standard"]
    # each skill is discoverable flat with its SKILL.md
    for name in res["linked"]:
        assert (host / "skills" / name / "SKILL.md").exists()


def test_claude_install_idempotent(fake_home, tmp_path):
    host = tmp_path / "dot-claude"
    first = ki.install("claude", harness_home=fake_home, host_dir=host)
    second = ki.install("claude", harness_home=fake_home, host_dir=host)
    assert sorted(first["linked"]) == sorted(second["linked"])
    assert (host / "skills" / "kata-bootstrap" / "SKILL.md").exists()


def test_refuses_to_clobber_non_kata_dir(fake_home, tmp_path):
    # a user's own directory already sits where a skill would link — must NOT be destroyed
    host = tmp_path / "dot-claude"
    victim = host / "skills" / "kata-bootstrap"
    victim.mkdir(parents=True)
    (victim / "USER_DATA.txt").write_text("precious", encoding="utf-8")
    with pytest.raises(ValueError, match="non-kata"):
        ki.install("claude", harness_home=fake_home, host_dir=host)
    assert (victim / "USER_DATA.txt").read_text(encoding="utf-8") == "precious"  # survived


def _deny_symlink(*a, **k):
    raise OSError("symlinks denied (forced copy branch)")


def test_replaces_own_managed_copy(fake_home, tmp_path, monkeypatch):
    # Force the COPY branch (marker only exists for copies) so the test is FS-independent
    # rather than passing only where symlinks are denied.
    monkeypatch.setattr(ki.os, "symlink", _deny_symlink)
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home, host_dir=host)
    assert res["method"] == ["copy"]
    assert (host / "skills" / "kata-bootstrap" / ki._MARKER).exists()
    ki.install("claude", harness_home=fake_home, host_dir=host)  # re-run: replaces the managed copy cleanly
    assert (host / "skills" / "kata-bootstrap" / "SKILL.md").exists()


def test_flat_link_rejects_duplicate_skill_names(tmp_path):
    home = tmp_path / "home"
    for cat in ("a", "b"):
        d = home / "skills" / cat / "dup"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: dup\n---\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate skill names"):
        ki.install("claude", harness_home=home, host_dir=tmp_path / "host")


def test_copy_project_rejects_ancestor_dest(tmp_path):
    # dest is an ANCESTOR of src → would rmtree the source; must be refused (red-team MAJOR-1)
    work = tmp_path / "work"
    src = work / "proj"
    src.mkdir(parents=True)
    (src / "keep.txt").write_text("precious", encoding="utf-8")
    with pytest.raises(ValueError, match="overlap"):
        ki.copy_project(src, work, overwrite=True)
    assert (src / "keep.txt").exists()  # source survived


def test_probe_token_not_in_prompt():
    # the expected answer must NOT appear in the prompt, else a prompt-echo false-positives (red-team F2)
    assert ki._PROBE_TOKEN not in ki._PROBE_PROMPT


def test_cli_with_parent_dir_writes_settings(fake_home, tmp_path):
    import kata_settings as ks

    parent = tmp_path / "Projects"
    parent.mkdir()
    host = tmp_path / "dot-claude"
    rc = ki.main(
        [
            "--platform", "claude",
            "--home", str(fake_home),
            "--host-dir", str(host),
            "--parent-dir", str(parent),
        ]
    )
    assert rc == 0
    saved = ks.read_settings(home=fake_home)
    assert Path(saved["parentDir"]) == parent.resolve()


def test_cli_confirm_claude(fake_home, tmp_path):
    rc = ki.main(["--platform", "claude", "--home", str(fake_home), "--confirm"])
    assert rc == 0
    import kata_settings as ks
    assert "claude" in ks.confirmed_platforms(home=fake_home)


def test_codex_is_not_installed_from_a_checkout(fake_home, tmp_path):
    """``install()`` gets no commit, so for Codex it links nothing and names the command that works."""
    host = tmp_path / "dot-codex"
    res = ki.install("codex", harness_home=fake_home, host_dir=host)
    assert res["platform"] == "codex" and res["ok"] is False and "bestEffort" not in res
    # PowerShell gets each word in quotes.
    assert "--platform codex" in res["notes"][0].replace("'", "") and "unknown platform" not in res["notes"][0]
    assert not host.exists()


def test_quick_is_noop(fake_home):
    res = ki.install("quick", harness_home=fake_home)
    assert res["noop"] is True and res["ok"] is True


def test_unknown_platform(fake_home):
    res = ki.install("banana", harness_home=fake_home)
    assert res["ok"] is False
    assert any("copy" in n for n in res["notes"])


def test_confirm_claude_is_host(tmp_path):
    res = ki.confirm_platform("claude", home=tmp_path)
    assert res["confirmed"] is True and res["detail"] == "host"
    assert "claude" in res["confirmedPlatforms"]


def test_confirm_codex_probe_ok(tmp_path):
    def good_runner(cmd):
        return 0, f"sure: {ki._PROBE_TOKEN}"
    res = ki.confirm_platform("codex", runner=good_runner, home=tmp_path)
    assert res["confirmed"] is True
    import kata_settings as ks
    assert "codex" in ks.confirmed_platforms(home=tmp_path)


def test_confirm_codex_probe_no_token(tmp_path):
    def bad_runner(cmd):
        return 0, "hello"
    res = ki.confirm_platform("codex", runner=bad_runner, home=tmp_path)
    assert res["confirmed"] is False
    import kata_settings as ks
    assert "codex" not in ks.confirmed_platforms(home=tmp_path)


def test_confirm_codex_cli_absent(tmp_path):
    def absent_runner(cmd):
        raise FileNotFoundError("codex not found")
    res = ki.confirm_platform("codex", runner=absent_runner, home=tmp_path)
    assert res["confirmed"] is False and "launch" in res["detail"]


def test_confirm_unknown_platform(tmp_path):
    res = ki.confirm_platform("banana", home=tmp_path)
    assert res["confirmed"] is False


def test_copy_project(tmp_path):
    src = tmp_path / "proj"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "f.txt").write_text("hi", encoding="utf-8")
    dest = tmp_path / "proj-copy"
    out = ki.copy_project(src, dest)
    assert out == dest.resolve()
    assert (dest / "sub" / "f.txt").read_text(encoding="utf-8") == "hi"


def test_copy_project_rejects_same(tmp_path):
    src = tmp_path / "p"
    src.mkdir()
    with pytest.raises(ValueError):
        ki.copy_project(src, src)


def test_copy_project_existing_dest(tmp_path):
    src = tmp_path / "p"
    src.mkdir()
    (src / "a.txt").write_text("a", encoding="utf-8")
    dest = tmp_path / "d"
    dest.mkdir()
    with pytest.raises(ValueError):
        ki.copy_project(src, dest)  # exists, no overwrite
    ki.copy_project(src, dest, overwrite=True)  # ok with overwrite
    assert (dest / "a.txt").exists()


def test_copy_project_copies_git_as_data_not_invoked(tmp_path):
    # a .git dir in the source is copied as plain files; no git process is run
    src = tmp_path / "vaultish"
    (src / ".git").mkdir(parents=True)
    (src / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    dest = tmp_path / "copy"
    ki.copy_project(src, dest)
    assert (dest / ".git" / "config").exists()  # copied verbatim, never executed


# ---------------------------------------------------------------------------
# Slice D tests: .agents/skills targeting + kiro probe + invariant (L-D, L-MP2)
# ---------------------------------------------------------------------------

def test_kiro_is_the_only_best_effort_platform():
    """Codex has its own install function and failure rule (DESIGN L37)."""
    assert ki._BEST_EFFORT == {"kiro"}


def test_kiro_besteffort_links_into_agents_skills(fake_home, tmp_path):
    """kiro best-effort install also targets .agents/skills/ (cross-tool standard)."""
    host = tmp_path / "dot-kiro"
    res = ki.install("kiro", harness_home=fake_home, host_dir=host)
    assert res["platform"] == "kiro" and res["bestEffort"] is True
    skills_dir = Path(res["skillsDir"])
    assert skills_dir.parts[-2:] == (".agents", "skills"), f"expected .agents/skills, got {skills_dir}"
    assert (host / ".agents" / "skills" / "kata-grill-standard" / "SKILL.md").exists()


def test_claude_still_links_into_skills_not_agents(fake_home, tmp_path):
    """claude install must NOT use .agents/skills — it keeps its own <host>/skills/ (unchanged)."""
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home, host_dir=host)
    skills_dir = Path(res["skillsDir"])
    assert skills_dir.parts[-1] == "skills"
    assert ".agents" not in skills_dir.parts, "claude must NOT use .agents/skills"
    assert (host / "skills" / "kata-bootstrap" / "SKILL.md").exists()


def test_confirm_kiro_probe_ok(tmp_path):
    """confirm_platform('kiro') with a token-returning stub confirms and records kiro."""
    def good_runner(cmd):
        return 0, f"answer: {ki._PROBE_TOKEN}"
    res = ki.confirm_platform("kiro", runner=good_runner, home=tmp_path)
    assert res["confirmed"] is True
    assert res["detail"] == "probe ok"
    import kata_settings as ks
    assert "kiro" in ks.confirmed_platforms(home=tmp_path)


def test_confirm_kiro_probe_no_token(tmp_path):
    """confirm_platform('kiro') with a stub that omits the token does NOT confirm."""
    def bad_runner(cmd):
        return 0, "something else entirely"
    res = ki.confirm_platform("kiro", runner=bad_runner, home=tmp_path)
    assert res["confirmed"] is False
    import kata_settings as ks
    assert "kiro" not in ks.confirmed_platforms(home=tmp_path)


def test_codex_probe_command_has_skip_git_repo_check():
    """The codex confirm-probe must include --skip-git-repo-check (codex-cli 0.142.3).

    Without it, `codex exec` refuses to run outside a trusted git dir; the probe must
    still keep exec/--sandbox read-only/prompt intact.
    """
    cmd = ki._PROBE_COMMANDS["codex"]()
    assert "--skip-git-repo-check" in cmd
    assert cmd[0:2] == ["codex", "exec"]
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[-1] == ki._PROBE_PROMPT
    # kiro probe is codex-specific change — untouched
    assert "--skip-git-repo-check" not in ki._PROBE_COMMANDS["kiro"]()


def test_real_probe_runner_closes_stdin(monkeypatch):
    """_real_probe_runner must pass stdin=DEVNULL so codex never blocks reading stdin."""
    import subprocess

    captured = {}

    class _Proc:
        returncode = 0
        stdout = ki._PROBE_TOKEN

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        return _Proc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    ki._real_probe_runner(["codex", "exec", "--skip-git-repo-check"])
    assert captured.get("stdin") is subprocess.DEVNULL
    assert captured.get("capture_output") is True
    assert captured.get("text") is True
    assert captured.get("timeout") == 120


def test_probe_commands_subset_of_command_builders():
    """Invariant (L-MP2): every probe-able platform must have a dispatch adapter.

    A confirmed platform is routable only when it also has a dispatch adapter —
    otherwise kata_dispatch.dispatch() would silently fail for it at runtime.
    """
    assert set(ki._PROBE_COMMANDS) <= set(kata_dispatch._COMMAND_BUILDERS), (
        "platforms in _PROBE_COMMANDS but missing dispatch adapter: "
        + str(set(ki._PROBE_COMMANDS) - set(kata_dispatch._COMMAND_BUILDERS))
    )


# ---------------------------------------------------------------------------
# CA-L42 — shared tier-family base-dir install fix (E5)
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_home_with_tier_base(tmp_path):
    """A harness home with a tier-family base dir (payload, NO SKILL.md).

    Models the real defect (SMOKE): ``kata-grill/`` holds ``RUBRIC.md`` +
    ``resources/`` but no ``SKILL.md``, and the sibling tier variant
    ``kata-grill-standard`` references ``../kata-grill/RUBRIC.md``. ``iter_skill_dirs``
    (SKILL.md-only) never returns the base dir, so a naive install dangles the ref.
    """
    home = tmp_path / "KataHarness"
    # a normal skill (has SKILL.md)
    (home / "skills" / "coordinate" / "kata-bootstrap").mkdir(parents=True)
    (home / "skills" / "coordinate" / "kata-bootstrap" / "SKILL.md").write_text(
        "---\nname: kata-bootstrap\n---\n", encoding="utf-8"
    )
    # a tier variant that references the shared base dir
    (home / "skills" / "plan" / "kata-grill-standard").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-grill-standard" / "SKILL.md").write_text(
        "---\nname: kata-grill-standard\n---\n"
        "**Method:** see [`../kata-grill/RUBRIC.md`](../kata-grill/RUBRIC.md).\n",
        encoding="utf-8",
    )
    # the shared tier-family base dir: payload, NO SKILL.md
    base = home / "skills" / "plan" / "kata-grill"
    (base / "resources").mkdir(parents=True)
    (base / "RUBRIC.md").write_text("# grill rubric — tier-invariant method\n", encoding="utf-8")
    (base / "resources" / "checklist.md").write_text("- one\n", encoding="utf-8")
    (home / "README.md").write_text("# KataHarness v0.1.0\n", encoding="utf-8")
    return home


def test_iter_shared_base_dirs_finds_payload_only_base(fake_home_with_tier_base):
    bases = ki.iter_shared_base_dirs(fake_home_with_tier_base)
    assert [p.name for p in bases] == ["kata-grill"]


def test_iter_shared_base_dirs_excludes_real_skill_dir(tmp_path):
    """The no-SKILL.md discriminator: a referenced sibling that IS a real skill
    (carries SKILL.md, already flat-linked) is NOT returned. (mutation proof)"""
    home = tmp_path / "KataHarness"
    (home / "skills" / "plan" / "kata-a").mkdir(parents=True)
    # kata-a references a sibling kata-b that is itself a real skill
    (home / "skills" / "plan" / "kata-a" / "SKILL.md").write_text(
        "---\nname: kata-a\n---\nsee ../kata-b/NOTES.md\n", encoding="utf-8"
    )
    (home / "skills" / "plan" / "kata-b").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-b" / "SKILL.md").write_text(
        "---\nname: kata-b\n---\n", encoding="utf-8"
    )
    (home / "skills" / "plan" / "kata-b" / "NOTES.md").write_text("x\n", encoding="utf-8")
    assert ki.iter_shared_base_dirs(home) == []


def test_iter_shared_base_dirs_excludes_empty_dir(tmp_path):
    """The payload discriminator: a referenced dir with no payload is skipped."""
    home = tmp_path / "KataHarness"
    (home / "skills" / "plan" / "kata-a").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-a" / "SKILL.md").write_text(
        "---\nname: kata-a\n---\nsee ../kata-empty/RUBRIC.md\n", encoding="utf-8"
    )
    (home / "skills" / "plan" / "kata-empty").mkdir(parents=True)  # exists but EMPTY
    assert ki.iter_shared_base_dirs(home) == []


def test_iter_shared_base_dirs_excludes_unreferenced_payload_dir(tmp_path):
    """Reference-driven: a payload-only dir NOT referenced by any skill is skipped."""
    home = tmp_path / "KataHarness"
    (home / "skills" / "plan" / "kata-a").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-a" / "SKILL.md").write_text(
        "---\nname: kata-a\n---\n(no relative refs)\n", encoding="utf-8"
    )
    (home / "skills" / "plan" / "kata-orphan").mkdir(parents=True)
    (home / "skills" / "plan" / "kata-orphan" / "DATA.md").write_text("y\n", encoding="utf-8")
    assert ki.iter_shared_base_dirs(home) == []


def test_iter_skill_dirs_contract_unchanged(fake_home_with_tier_base):
    """CA-L42: iter_skill_dirs keeps its exact contract — base dir NOT included."""
    names = sorted(p.name for p in ki.iter_skill_dirs(fake_home_with_tier_base))
    assert names == ["kata-bootstrap", "kata-grill-standard"]
    assert "kata-grill" not in names


def test_claude_install_links_base_dir_symlink(fake_home_with_tier_base, tmp_path):
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home_with_tier_base, host_dir=host)
    assert "kata-grill" in res["baseDirsLinked"]
    # the base dir's payload resolves at the host flat location
    assert (host / "skills" / "kata-grill" / "RUBRIC.md").exists()
    # the tier variant's ../kata-grill/RUBRIC.md relative reference now resolves
    ref = host / "skills" / "kata-grill-standard" / ".." / "kata-grill" / "RUBRIC.md"
    assert ref.resolve().exists(), "the dangling ../kata-grill/RUBRIC.md ref must resolve"


def test_claude_install_links_base_dir_copy(fake_home_with_tier_base, tmp_path, monkeypatch):
    monkeypatch.setattr(ki.os, "symlink", _deny_symlink)  # force copy mode
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home_with_tier_base, host_dir=host)
    assert "kata-grill" in res["baseDirsLinked"]
    assert (host / "skills" / "kata-grill" / "RUBRIC.md").exists()
    assert (host / "skills" / "kata-grill" / ki._MARKER).exists()  # kata-managed copy
    ref = host / "skills" / "kata-grill-standard" / ".." / "kata-grill" / "RUBRIC.md"
    assert ref.resolve().exists()


def test_install_linked_list_excludes_base_dir(fake_home_with_tier_base, tmp_path):
    """BC: the base dir goes in its own key, never in 'linked' (existing contract)."""
    host = tmp_path / "dot-claude"
    res = ki.install("claude", harness_home=fake_home_with_tier_base, host_dir=host)
    assert sorted(res["linked"]) == ["kata-bootstrap", "kata-grill-standard"]
    assert "kata-grill" not in res["linked"]


def test_uninstall_removes_base_dir_but_leaves_non_kata_intact(
    fake_home_with_tier_base, tmp_path
):
    """Uninstall removes only kata-managed entries (base dir included). (mutation proof)"""
    host = tmp_path / "dot-claude"
    ki.install("claude", harness_home=fake_home_with_tier_base, host_dir=host)
    assert (host / "skills" / "kata-grill" / "RUBRIC.md").exists()
    # a user's own dir occupying a slot must survive uninstall
    victim = host / "skills" / "user-thing"
    victim.mkdir()
    (victim / "MINE.txt").write_text("precious", encoding="utf-8")
    res = ki.uninstall("claude", harness_home=fake_home_with_tier_base, host_dir=host)
    assert not (host / "skills" / "kata-grill").exists(), "kata base dir must be removed"
    assert (victim / "MINE.txt").read_text(encoding="utf-8") == "precious"  # left intact
    assert any("user-thing" in p for p in res["leftIntact"])


# The 5 frozen engine fns (D128, MD5-verified per STATE.md) must stay byte-identical.
# CA-L43: this initiative freezes the list; E5 is ADDITIVE only.
_FROZEN_FIVE_MD5 = {
    "install": "7cad389a36ea3831dd1748af1302aafb",
    "copy_project": "138fdfb8d3b87b5744b4aa9b170856fb",
    "confirm_platform": "2c098b3801b978950324182c54e36073",
    "_flat_link_skills": "d75d4f30b78434ce3d884a6a7234e9ab",
    "_link_or_copy": "ede13dac66b693e02fd4041e196bcc2a",
}


def test_frozen_five_byte_identical():
    import hashlib
    import inspect

    for name, expected in _FROZEN_FIVE_MD5.items():
        src = inspect.getsource(getattr(ki, name))
        got = hashlib.md5(src.encode("utf-8")).hexdigest()
        assert got == expected, (
            f"FROZEN-FIVE VIOLATION: {name} source changed "
            f"(expected {expected}, got {got}) — CA-L43 forbids editing it"
        )


# ---------------------------------------------------------------------------
# Codex, and the installed copy for both hosts (DESIGN L3, L4, L30, L31, L37)
# ---------------------------------------------------------------------------

COMMIT, OTHER = "a" * 40, "b" * 40
SHARED = ("kata-diagnose", "kata-grill", "kata-plan", "kata-review")
SKILLS = Path(".agents", "skills")
REPO = Path(__file__).resolve().parents[2]
needs_links = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


def _put(root, files):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8", newline="\n")
    return root


def _checkout(root):
    """A small Kata checkout with its tool environment."""
    adapter = {path.relative_to(REPO).as_posix(): path.read_text(encoding="utf-8")
               for path in (REPO / "adapters" / "codex").rglob("*") if path.suffix in (".md", ".json", ".py")}
    return _put(root, {
        "README.md": "# KataHarness v0.1.0\n", "AGENTS.md": "agents\n", "docs/SETUP.md": "setup\n",
        "protocol/state.md": "state\n", "tools/kata_install.py": "", "tools/pyproject.toml": "[project]\n",
        "adapters/claude/commands/kata-start.md": "start\n",
        **adapter,
        "skills/coordinate/kata-loop/SKILL.md": "---\nname: kata-loop\n---\nloop\n",
        **{f"skills/plan/{name}-standard/SKILL.md": f"---\nname: {name}-standard\n---\nsee ../{name}/RUBRIC.md\n"
           for name in SHARED},
        **{f"skills/plan/{name}/RUBRIC.md": f"rubric of {name}\n" for name in SHARED},
        "modules/closeout/kata-closeout/SKILL.md": "---\nname: kata-closeout\n---\nclose\n",
        kata_host_settings.venv_python_rel(): "",
    })


NAMES = {"kata-loop", "kata-closeout", *SHARED, *(f"{name}-standard" for name in SHARED)}


@pytest.fixture()
def kata(tmp_path, user_home, monkeypatch, capsys):
    """A checkout, the exported files of a commit, and the installer. Only ``uv`` is replaced, by a small stand-in."""
    def environment(source, staging, tools_python, deps):
        _put(staging, {str(install_set.set_python("")): "", "venv/lib/yaml.py": "yaml\n"})
        return {"version": "3.13", "base": str(tools_python)}

    monkeypatch.setattr(install_set, "_make_environment", environment)
    monkeypatch.setattr(codex_app, "folder", lambda: None)  # this computer may have the app
    home = _checkout(tmp_path / "checkout")
    source = shutil.copytree(home, tmp_path / "source")
    root = Path(os.path.realpath(user_home)) / ".kata-install"

    def run(*args, platform="codex", commit=COMMIT, source=source):
        given = ["--git-sha", commit] * bool(commit) + ["--set-source", str(source)] * bool(source)
        capsys.readouterr()
        code = ki.main(["--platform", platform, "--home", str(home), "--json", *given, *args])
        out, err = capsys.readouterr()
        return code, json.loads(out or "{}"), err

    return SimpleNamespace(
        home=home, source=source, root=root, user=user_home, skills=user_home / SKILLS, run=run,
        set=lambda commit=COMMIT, platform="codex": root / "sets" / f"{platform}-{commit}",
        current=lambda: install_set.read_current(root),
        findings=lambda commit=COMMIT: install_set.check_host_files("codex", user_home, root / "sets" / f"codex-{commit}"),
    )


def _copies(monkeypatch):
    monkeypatch.setattr(ki.os, "symlink", _deny_symlink)


@needs_links
def test_l30_settings_of_the_installed_copy_lie_beside_it_and_survive_the_next_version(kata, monkeypatch):
    """The skills write settings during a run. In the copy itself that would count as an altered file."""
    monkeypatch.delenv("KATA_HOME", raising=False)
    (kata.home / ".kata-settings.json").write_text(json.dumps({"parentDir": "/work", "vaultDir": "/vault", "confirmedPlatforms": ["claude"]}))
    assert kata.run()[0] == 0
    ks = importlib.import_module("kata_settings")
    monkeypatch.setattr(ks, "__file__", str(kata.set() / "tools" / "kata_settings.py"))
    assert (ks.read_settings()["parentDir"], ks.read_settings()["vaultDir"]) == ("/work", "/vault")  # known from the checkout
    assert "confirmedPlatforms" not in ks.read_settings()
    assert ks.first_run_required()["required"] is True
    ks.record_first_run(COMMIT)
    ks.record_vault_decline()
    assert ks.settings_path() == ks.settings_path(ks.harness_home()) == kata.root / ".kata-settings.json"
    assert kata.findings() == [] and install_set.verify(kata.set()) == []
    assert ks.first_run_required()["required"] is False

    assert kata.run(commit=OTHER)[0] == 0
    monkeypatch.setattr(ks, "__file__", str(kata.set(OTHER) / "tools" / "kata_settings.py"))
    assert ks.first_run_required()["reason"] == "sha-mismatch"  # a new version asks again
    assert ks.read_settings()["acceptedDefaults"]["vault-recommendation"]["v"] == COMMIT
    before = (kata.home / ".kata-settings.json").read_bytes()
    assert kata.run("--uninstall", commit=None, source=None)[0] == 0
    assert not kata.root.exists() and (kata.home / ".kata-settings.json").read_bytes() == before


@needs_links
def test_l30_a_parent_folder_given_for_codex_is_kept_for_codex(kata, tmp_path):
    assert kata.run("--parent-dir", str(tmp_path))[0] == 0
    assert json.loads((kata.root / ".kata-settings.json").read_text())["parentDir"] == str(tmp_path.resolve())
    assert not (kata.home / ".kata-settings.json").exists()


@needs_links
def test_a8_1_codex_default_folder_shared_folders_and_bindings(kata):
    code, result, _ = kata.run()
    assert (code, result["ok"], result["platform"]) == (0, True, "codex")
    assert set(os.listdir(kata.skills)) == NAMES
    assert sorted(result["baseDirsLinked"]) == sorted(SHARED) and "bestEffort" not in result
    built = kata.set()
    assert result["set"] == str(built) == kata.current()["codex"]["path"]
    assert (built / "adapters/codex/BINDINGS.md").is_file()
    # Every link leads into the set, and a skill finds its shared folder through the installed place.
    assert all((kata.skills / name).resolve().is_relative_to(built) for name in NAMES)
    assert (kata.skills / "kata-grill" / "RUBRIC.md").read_text(encoding="utf-8") == "rubric of kata-grill\n"
    record = json.loads((kata.root / "host-codex.json").read_text(encoding="utf-8"))
    assert record["commit"] == COMMIT and record["hostDir"] == os.path.realpath(kata.user)
    assert "kata-grill/RUBRIC.md" in record["files"] and kata.findings() == []


def test_a8_1_a_given_host_folder_keeps_its_meaning(kata, tmp_path):
    code, result, _ = kata.run("--host-dir", str(tmp_path / "host"), "--install-root", str(tmp_path / "root"))
    assert code == 0 and result["skillsDir"] == str((tmp_path / "host" / SKILLS).resolve())
    assert set(os.listdir(tmp_path / "host" / SKILLS)) == NAMES
    assert (tmp_path / "root" / "current.json").is_file()
    assert os.listdir(kata.user) == []


def test_a8_1_the_banner_follows_a_codex_install(kata, capsys):
    code = ki.main(["--platform", "codex", "--home", str(kata.home), "--git-sha", COMMIT, "--set-source", str(kata.source)])
    assert code == 0 and "KataHarness installed   [codex * 6 skills" in capsys.readouterr().out


def _without(*rels):
    def change(kata, monkeypatch):
        for rel in rels:
            shutil.rmtree(kata.source / rel) if (kata.source / rel).is_dir() else (kata.source / rel).unlink()
    return change


def _no_skills(kata, monkeypatch):
    for path in kata.source.rglob("SKILL.md"):
        path.unlink()


def _no_uv(kata, monkeypatch):
    def fail(*args):
        raise install_set.SetError("package rich is not in the cache")
    monkeypatch.setattr(install_set, "_make_environment", fail)


@pytest.mark.parametrize(("change", "why"), [
    (_no_skills, "no skill"),
    (_without("adapters/codex/BINDINGS.md"), "BINDINGS.md"),
    (_without("skills/plan/kata-grill"), "kata-grill"),
    (_without(*(f"skills/plan/{name}-standard" for name in SHARED)), "shared folders"),
    (_no_uv, "package rich"),
], ids=["no-skills", "no-bindings", "one-shared-folder", "no-shared-folders", "no-packages"])
def test_a8_2_an_incomplete_copy_fails_and_changes_nothing(kata, monkeypatch, change, why):
    change(kata, monkeypatch)
    code, result, _ = kata.run()
    assert code != 0 and result["ok"] is False and why in " ".join(result["notes"])
    assert not kata.skills.exists() and kata.current() == {}
    assert not (kata.home / ".kata-version").exists()


@pytest.mark.parametrize("given", [{"commit": None}, {"source": None}, {"commit": "unknown"}, {"commit": "abc1234"}])
def test_a8_2_no_commit_or_no_exported_files_fails(kata, given):
    code, result, _ = kata.run(**given)
    assert code != 0 and result["ok"] is False and "commit" in result["notes"][0]
    assert os.listdir(kata.user) == []
    assert "no commit was supplied with its exported files" in result["notes"][0]


def test_a8_2_no_tool_environment_fails_and_names_the_command(kata):
    shutil.rmtree(kata.home / "tools" / ".venv")
    code, result, _ = kata.run()
    assert code != 0 and result["ok"] is False
    assert f'uv sync --frozen --project "{kata.home.as_posix()}/tools"' in result["notes"][0]
    assert os.listdir(kata.user) == []


@pytest.mark.parametrize("verb", ["--update", "--factory-reset"])
def test_a8_2_a_failed_update_or_reset_touches_no_other_state(kata, verb):
    kata.run()
    before = {path: path.read_bytes() for path in (kata.home / ".kata-version", kata.root / "current.json")}
    overlay = _put(kata.home, {".kata-overlay/materialized.json": "{}\n"}) / ".kata-overlay/materialized.json"
    code, result, _ = kata.run(verb, commit=OTHER, source=None)
    assert code != 0 and result["ok"] is False
    assert {path: path.read_bytes() for path in before} == before
    assert overlay.read_text(encoding="utf-8") == "{}\n" and kata.findings() == []


@needs_links
def test_a8_2_an_install_that_does_not_check_out_is_not_ok(kata, monkeypatch):
    """The check runs again after the install: here one entry was not linked."""
    link = ki._flat_link_skills

    def forgets_one(*args):
        result = link(*args)
        (kata.skills / "kata-loop").unlink()
        return result

    monkeypatch.setattr(ki, "_flat_link_skills", forgets_one)
    code, result, _ = kata.run()
    assert code != 0 and result["ok"] is False and "kata-loop" in " ".join(result["notes"])


def test_a8_3_altered_and_foreign_entries_are_listed_before_linking(kata, monkeypatch):
    _copies(monkeypatch)
    kata.run()
    _put(kata.skills, {"kata-loop/SKILL.md": "mine\n"})
    (kata.skills / "kata-closeout" / ki._MARKER).unlink()
    shutil.rmtree(kata.skills / "kata-grill")
    before, current = _tree(kata.skills), kata.current()
    _put(kata.source, {"skills/coordinate/kata-loop/SKILL.md": "newer\n"})
    code, result, _ = kata.run("--update", commit=OTHER)
    assert code == 5 and result["ok"] is False
    skills = Path(os.path.realpath(kata.skills))
    assert result["findings"] == [
        {"path": str(skills / "kata-closeout"), "kind": "foreign"},
        {"path": str(skills / "kata-loop" / "SKILL.md"), "kind": "altered"},
    ]
    notes = " ".join(result["notes"])
    assert "--replace-altered" in notes and str(skills / "kata-closeout") in notes
    assert _tree(kata.skills) == before and kata.current() == current

    # The operator's OK covers altered copies. A foreign entry stays until the operator moves it.
    code, result, _ = kata.run("--update", "--replace-altered", commit=OTHER)
    assert code == 5 and [finding["kind"] for finding in result["findings"]] == ["foreign"]
    assert _tree(kata.skills) == before and kata.current() == current
    shutil.move(kata.skills / "kata-closeout", kata.user / "moved")
    assert kata.run("--update", "--replace-altered", commit=OTHER)[0] == 0
    assert (kata.skills / "kata-loop" / "SKILL.md").read_text(encoding="utf-8") == "newer\n"
    assert kata.findings(OTHER) == []


def _tree(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_a8_3_a_first_install_beside_a_foreign_skill_leaves_no_current_copy(kata):
    _put(kata.skills, {"kata-loop/SKILL.md": "mine\n", "my-own/SKILL.md": "mine\n"})
    code, result, _ = kata.run()
    assert code == 5 and [finding["kind"] for finding in result["findings"]] == ["foreign"]
    assert sorted(os.listdir(kata.skills)) == ["kata-loop", "my-own"] and kata.current() == {}


@needs_links
@pytest.mark.parametrize("commit", [COMMIT, OTHER], ids=["same-commit", "next-commit"])
def test_a8_3_an_edit_through_a_link_is_listed_before_the_copy_is_replaced(kata, commit):
    kata.run()
    edited = kata.skills / "kata-loop" / "SKILL.md"
    edited.write_text("mine\n", encoding="utf-8")
    _put(kata.skills, {"kata-grill/extra.md": "mine\n"})
    code, result, _ = kata.run(commit=commit)
    inside = kata.set() / "skills"
    assert code == 5 and result["findings"] == [
        {"path": str(inside / "coordinate/kata-loop/SKILL.md"), "kind": "altered"},
        {"path": str(inside / "plan/kata-grill/extra.md"), "kind": "altered"},
    ]
    assert edited.read_text(encoding="utf-8") == "mine\n"
    assert kata.run("--replace-altered", commit=commit)[0] == 0
    assert "loop" in edited.read_text(encoding="utf-8") and kata.findings(commit) == []


@needs_links
def test_a8_3_an_edit_in_a_module_skill_is_listed_too(kata):
    kata.run()
    (kata.skills / "kata-closeout" / "SKILL.md").write_text("mine\n", encoding="utf-8")
    code, result, _ = kata.run(commit=OTHER)
    assert code == 5
    assert result["findings"] == [{"path": str(kata.set() / "modules/closeout/kata-closeout/SKILL.md"), "kind": "altered"}]


def test_a8_3_an_edit_in_a_copy_that_is_not_current_is_listed_too(kata):
    kata.run()
    kata.run(commit=OTHER)
    edited = kata.set() / "skills/coordinate/kata-loop/SKILL.md"
    edited.write_text("mine\n", encoding="utf-8")
    code, result, _ = kata.run()
    assert code == 5 and result["findings"] == [{"path": str(edited), "kind": "altered"}]
    assert edited.read_text(encoding="utf-8") == "mine\n" and kata.current()["codex"]["commit"] == OTHER


def test_bc_6_kiro_gets_no_installed_copy(kata, tmp_path):
    code, result, _ = kata.run("--host-dir", str(tmp_path / "host"), platform="kiro")
    assert code == 0 and "set" not in result and not kata.root.exists()


@needs_links
def test_a8_1_an_install_root_inside_the_checkout_works(kata):
    given = ("--install-root", str(kata.home / "inside"))
    assert kata.run(*given)[0] == 0 and set(os.listdir(kata.skills)) == NAMES
    assert kata.run(*given)[0] == 0 and set(os.listdir(kata.skills)) == NAMES


@needs_links
def test_a8_3_a_copy_without_a_readable_record_needs_the_operators_word(kata):
    kata.run()
    (kata.set() / "kata-set.json").unlink()
    code, result, _ = kata.run()
    assert code == 5 and result["findings"] == [{"path": str(kata.set()), "kind": "altered"}]
    assert kata.run("--replace-altered")[0] == 0 and kata.findings() == []


@needs_links
def test_l37_what_kata_can_put_right_needs_no_question(kata):
    """Missing entries, and Kata's own links and copies of another commit."""
    kata.run()
    (kata.skills / "kata-loop").unlink()
    (kata.set() / "docs" / "SETUP.md").write_text("damaged, but no skill\n", encoding="utf-8")
    code, _, _ = kata.run(commit=OTHER)
    assert code == 0 and kata.findings(OTHER) == []
    assert all((kata.skills / name).resolve().is_relative_to(kata.set(OTHER)) for name in NAMES)


@pytest.mark.parametrize("copies", [pytest.param(False, marks=needs_links, id="links"), pytest.param(True, id="copies")])
def test_l37_a_skill_that_the_new_commit_no_longer_has_is_removed(kata, monkeypatch, copies):
    if copies:
        _copies(monkeypatch)
    kata.run()
    for name in ("kata-gone", "kata-taken"):
        _put(kata.source, {f"skills/plan/{name}/SKILL.md": f"---\nname: {name}\n---\n"})
    kata.run(commit=OTHER)
    # The operator has put a folder of their own at one of the names.
    taken = kata.skills / "kata-taken"
    shutil.rmtree(taken) if copies else taken.unlink()
    _put(taken, {"mine.md": "mine\n"})
    for name in ("kata-gone", "kata-taken"):
        shutil.rmtree(kata.source / "skills" / "plan" / name)
    assert kata.run(commit="c" * 40)[0] == 0
    assert set(os.listdir(kata.skills)) == NAMES | {"kata-taken"} and os.listdir(taken) == ["mine.md"]


@needs_links
def test_l37_no_link_into_a_checkout_is_left(kata):
    """Before this, the installer linked Codex skills from the checkout. All of these names go or move."""
    _put(kata.home, {"skills/plan/kata-draft/SKILL.md": "not committed\n"})
    ki._flat_link_skills(kata.home, kata.user, ".agents/skills")
    (kata.skills / "kata-old").symlink_to(kata.home / "skills" / "plan" / "kata-old")  # renamed since
    (kata.skills / "elsewhere").symlink_to(kata.user)
    assert kata.run()[0] == 0
    assert set(os.listdir(kata.skills)) == NAMES | {"elsewhere"}
    links = [path for path in kata.skills.iterdir() if path.is_symlink()]
    assert len(links) == len(NAMES) + 1
    assert not any(path.resolve().is_relative_to(kata.home.resolve()) for path in links)


def _overlay(kata):
    _put(kata.home, {
        ".kata-overlay/overlay.json": json.dumps({"schema": 1, "skills": {"kata-loop": {
            "append": [{"anchor": None, "markdown": "with overlay"}]}}}),
        # An edit in the checkout must not come along with the overlay.
        "skills/coordinate/kata-loop/SKILL.md": "---\nname: kata-loop\n---\nnot committed\n",
        "skills/coordinate/kata-loop/extra.md": "not committed\n",
    })
    return kata.skills / "kata-loop"


@needs_links
@pytest.mark.parametrize("verb", [(), ("--update",)], ids=["install", "update"])
def test_a8_4_an_overlay_is_no_mismatch_and_starts_from_the_commit(kata, verb):
    slot = _overlay(kata)
    for commit in (COMMIT, COMMIT, OTHER):
        code, result, _ = kata.run(*verb, commit=commit)
        assert (code, result["ok"]) == (0, True)
        text = (slot / "SKILL.md").read_text(encoding="utf-8")
        assert "with overlay" in text and "loop" in text and "not committed" not in text
        assert not (slot / "extra.md").exists() and not slot.is_symlink()
        assert kata.findings(commit) == []


@needs_links
def test_a8_4_a_factory_reset_returns_to_the_commit(kata):
    slot = _overlay(kata)
    kata.run()
    code, result, _ = kata.run("--factory-reset")
    assert (code, result["ok"], slot.is_symlink(), kata.findings()) == (0, True, True, [])
    slots = json.loads((kata.home / ".kata-overlay/materialized.json").read_text(encoding="utf-8"))["slots"]
    assert slots == {}


@needs_links
def test_a8_3_an_altered_overlay_copy_is_not_overwritten(kata):
    slot = _overlay(kata)
    kata.run()
    _put(slot, {"SKILL.md": "mine\n"})
    assert kata.run("--update")[0] == 5 and (slot / "SKILL.md").read_text(encoding="utf-8") == "mine\n"


def test_l37_the_result_names_what_replaces_each_command(kata):
    _, result, _ = kata.run()
    assert result["commands"] == ki._CODEX_COMMANDS
    commands = {path.stem for path in (REPO / "adapters" / "claude" / "commands").glob("*.md")}
    assert set(ki._CODEX_COMMANDS) == commands
    bindings = (REPO / "adapters" / "codex" / "BINDINGS.md").read_text(encoding="utf-8")
    skills = {path.name for path in ki.iter_skill_dirs(REPO)}
    for command, instead in ki._CODEX_COMMANDS.items():
        row = next(line for line in bindings.splitlines() if f"`/{command}`" in line)
        name = next(word for word in instead.split() if word.startswith("k"))
        assert name in row or (name == command and "same name" in row)
        assert name in skills or instead == "krun status"


# --program-dir (L31, AM-43)


def test_am_43_a_temporary_program_folder_is_refused_on_every_platform(kata, tmp_path):
    assert krun_env.lies_in(tmp_path, krun_env.DEFAULT_DEPS.temp_dirs), "tmp_path is the temporary folder of this test"
    for platform in ("claude", "codex"):
        code, result, err = kata.run("--program-dir", str(tmp_path), platform=platform)
        assert code == 2 and result == {} and "--program-dir" in err
    assert os.listdir(kata.user) == []


def test_l31_program_folders_are_recorded_and_kept(kata):
    folder = str(Path(os.path.abspath(os.sep)))
    assert kata.run("--program-dir", folder)[0] == 0
    assert kata.current()["codex"]["programDirs"] == [folder]
    kata.run("--update", commit=OTHER)
    assert kata.current()["codex"]["programDirs"] == [folder]


def test_l31_the_folder_of_the_codex_app_is_recorded_without_the_option(kata, tmp_path, monkeypatch):
    app = str(Path(os.path.abspath(os.sep)))  # not a temporary folder, which is refused
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(codex_app, "folder", lambda: app)
    assert kata.run()[0] == 0 and kata.current()["codex"]["programDirs"] == [app]


# Uninstall


def _leftovers(kata):
    for name in (".source-x", "sets/.building-codex-x", "sets/.replaced-codex-x", "sets/.building-claude-x"):
        _put(kata.root, {f"{name}/file": ""})


def _uninstall(kata, *args, **more):
    return kata.run("--uninstall", *args, commit=None, source=None, **more)


@needs_links
def test_l37_uninstall_removes_links_copies_and_leftovers(kata):
    _overlay(kata)
    kata.run()
    kata.run(commit=OTHER)
    kata.run("--host-dir", str(kata.user / ".claude"), platform="claude")
    (kata.skills / "from-checkout").symlink_to(kata.home / "skills")
    _put(kata.skills, {"my-own/SKILL.md": "mine\n"})
    _leftovers(kata)
    before = _tree(kata.root)

    code, plan, _ = _uninstall(kata, "--dry-run")
    assert code == 0 and _tree(kata.root) == before and (kata.skills / "kata-loop").exists()

    code, result, _ = _uninstall(kata)
    assert (code, result["ok"]) == (0, True)
    assert plan["wouldRemove"] == result["removed"]
    assert {*NAMES, "from-checkout", str(kata.set()), str(kata.set(OTHER))} <= set(result["removed"])
    assert os.listdir(kata.skills) == ["my-own"] and result["leftIntact"] == [str(kata.skills / "my-own")]
    # Claude Code's copy is still there and still the current one.
    assert sorted(os.listdir(kata.root)) == ["current.json", "sets"] and list(kata.current()) == ["claude"]
    assert sorted(os.listdir(kata.root / "sets")) == [".building-claude-x", f"claude-{COMMIT}"]
    assert _uninstall(kata)[0] == 0


@needs_links
def test_l37_uninstalling_the_last_host_leaves_no_folder(kata):
    kata.run()
    assert _uninstall(kata)[0] == 0 and not kata.root.exists()


@needs_links
def test_l37_a_copy_that_another_host_folder_uses_stays(kata, tmp_path):
    kata.run("--host-dir", str(tmp_path / "host"))
    code, result, _ = _uninstall(kata)
    assert code == 0 and result["removed"] == []
    assert str(tmp_path / "host") in " ".join(result["notes"])
    assert kata.set().is_dir() and (tmp_path / "host" / SKILLS / "kata-loop" / "SKILL.md").is_file()
    assert _uninstall(kata, "--host-dir", str(tmp_path / "host"))[0] == 0 and not kata.root.exists()


def test_l37_a_folder_link_among_the_copies_is_removed_and_not_followed(kata, tmp_path):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    kata.run()
    outside = _put(tmp_path / "outside", {"file": "keep\n"})
    (kata.root / "sets" / "codex-link").symlink_to(outside)
    assert _uninstall(kata)[0] == 0 and (outside / "file").is_file() and not kata.root.exists()


# Claude Code


def test_l37_claude_code_gets_the_command_and_keeps_live_links(kata):
    host = kata.user / ".claude"
    code, result, _ = kata.run(platform="claude")
    assert (code, result["ok"]) == (0, True)
    assert result["set"] == str(kata.set(platform="claude")) == kata.current()["claude"]["path"]
    assert not (kata.set(platform="claude") / "skills").exists()
    if os.name != "nt":
        assert (host / "skills" / "kata-loop").resolve() == (kata.home / "skills/coordinate/kata-loop").resolve()
    assert (host / "commands" / "kata-start.md").exists()
    assert not (kata.root / "host-claude.json").exists()


@pytest.mark.parametrize("verb", ["--update", "--factory-reset"])
def test_l37_claude_code_gets_the_new_copy_with_every_verb(kata, verb):
    kata.run(platform="claude")
    assert kata.run(verb, platform="claude", commit=OTHER)[0] == 0
    assert kata.current()["claude"]["commit"] == OTHER


@pytest.mark.parametrize(("given", "change", "why"), [
    ({"commit": "unknown", "source": None}, None, "commit"),
    ({}, _no_uv, "package rich"),
    ({}, lambda kata, monkeypatch: shutil.rmtree(kata.home / "tools" / ".venv"), "uv sync --frozen"),
], ids=["no-commit", "no-packages", "no-tool-environment"])
def test_l37_claude_code_is_installed_as_today_when_the_copy_cannot_be_made(kata, monkeypatch, given, change, why):
    if change:
        change(kata, monkeypatch)
    code, result, err = kata.run("--host-dir", str(kata.user / "c d"), platform="claude", **given)
    assert (code, result["ok"], result["set"]) == (0, True, None)
    assert len(result["linked"]) == 6 and (kata.user / "c d" / "skills" / "kata-loop" / "SKILL.md").is_file()
    note = result["notes"][-1]
    assert why in note and "worktrees cannot be created" in note and note in err
    assert ki._reinstall_command("claude", kata.home, str(kata.user / "c d")) in note
    assert kata.current() == {}


def test_l30_the_reinstall_command_is_exact_on_every_system(tmp_path):
    home, host = tmp_path / "it's here", tmp_path / "host"
    posix = ki._reinstall_command("claude", home, str(host), "root dir", os_name="posix")
    words = shlex.split(posix)
    assert words == [f"KATA_SRC={home}", "sh", f"{home}/install.sh", "--platform", "claude",
                     "--host-dir", str(host), "--install-root", "root dir"]
    windows = ki._reinstall_command("codex", home, os_name="nt")
    quoted = "'" + str(home).replace("'", "''")
    assert windows.startswith(f"$env:KATA_SRC = {quoted}'; & {quoted}")
    assert windows.endswith("install.ps1' '--platform' 'codex'")


def test_bc_5_a_plain_claude_install_does_not_look_at_the_install_root(kata):
    code, result, _ = kata.run(platform="claude", commit=None, source=None)
    assert code == 0 and "set" not in result and not kata.root.exists()


def test_l37_uninstalling_claude_code_removes_its_copy(kata, tmp_path):
    kata.run(platform="claude")
    kata.run()
    _leftovers(kata)
    # Another host folder: the copy in the default place may still be in use, so it stays.
    code, result, _ = _uninstall(kata, "--host-dir", str(tmp_path / "other"), platform="claude")
    assert code == 0 and kata.set(platform="claude").is_dir()
    code, plan, _ = _uninstall(kata, "--dry-run", platform="claude")
    assert code == 0 and str(kata.set(platform="claude")) in plan["wouldRemove"] and kata.set(platform="claude").is_dir()
    code, result, _ = _uninstall(kata, platform="claude")
    assert code == 0 and str(kata.set(platform="claude")) in result["removed"]
    assert list(kata.current()) == ["codex"] and kata.set().is_dir() and not kata.set(platform="claude").exists()
    assert not (kata.root / "sets" / ".building-claude-x").exists() and (kata.root / "sets" / ".building-codex-x").exists()


def test_l37_uninstalling_claude_code_with_a_named_install_root(kata, tmp_path):
    given = ("--host-dir", str(tmp_path / "host"), "--install-root", str(tmp_path / "root"))
    kata.run(*given, platform="claude")
    assert (tmp_path / "root" / "current.json").is_file()
    assert _uninstall(kata, *given, platform="claude")[0] == 0 and not (tmp_path / "root").exists()


# Hooks for Codex (L4)


def _hooks(kata, *args):
    return kata.run(*args, commit=None, source=None)


def test_l4_codex_hooks_are_added_below_the_users_own_folder_only(kata):
    kata.run()
    before = {name for name in os.listdir(kata.user)}
    own = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "mine"}]}]}}
    place = _put(kata.user, {".codex/hooks.json": json.dumps(own)}) / ".codex" / "hooks.json"

    code, result, err = _hooks(kata, "--install-hooks")
    assert code == 2 and "consent" in err and json.loads(place.read_text(encoding="utf-8")) == own
    assert "Codex" in err and "Claude" not in err

    code, result, _ = _hooks(kata, "--install-hooks", "--dry-run", "--yes")
    assert code == 0 and result["changed"] and json.loads(place.read_text(encoding="utf-8")) == own

    code, result, err = _hooks(kata, "--install-hooks", "--yes")
    hooks = json.loads(place.read_text(encoding="utf-8"))["hooks"]
    assert code == 0 and result["path"] == str(place) and "GLOBAL Codex hooks" in err
    assert "do nothing in a project without Kata" in err and "default branch" not in err  # Codex gets no Git guard
    assert hooks["SessionStart"][0] == own["hooks"]["SessionStart"][0] and len(hooks["SessionStart"]) == 2
    command = hooks["PreCompact"][0]["hooks"][0]["command"]
    assert command.startswith(f'"{kata.set().as_posix()}/venv/') and " -B " in command
    assert set(os.listdir(kata.user)) == before | {".codex"}

    code, _, _ = _hooks(kata, "--uninstall-hooks", "--yes")
    assert code == 0 and json.loads(place.read_text(encoding="utf-8")) == own


def test_l4_the_hooks_folder_follows_codex_home_and_host_dir(kata, tmp_path, monkeypatch):
    kata.run()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    assert _hooks(kata, "--install-hooks", "--yes")[1]["path"] == str((tmp_path / "codex-home" / "hooks.json").resolve())
    # --host-dir stands for the home folder on Codex, also here. It is named by the operator, so it wins.
    place = tmp_path / "host" / ".codex" / "hooks.json"
    assert _hooks(kata, "--install-hooks", "--yes", "--host-dir", str(tmp_path / "host"))[1]["path"] == str(place.resolve())
    assert place.is_file() and not (kata.user / ".codex").exists()


@pytest.mark.parametrize("verb", ["--install-hooks", "--uninstall-hooks"])
def test_l4_codex_hooks_need_an_installed_copy(kata, verb):
    code, result, err = _hooks(kata, verb, "--yes")
    assert code == 3 and result == {} and "--platform codex" in err
    assert os.listdir(kata.user) == []


def test_l4_an_unsupported_platform_still_exits_3(kata, capsys):
    code = ki.main(["--platform", "kiro", "--home", str(kata.home), "--install-hooks", "--yes"])
    assert code == 3 and "codex" in capsys.readouterr().err
    assert os.listdir(kata.user) == []


@needs_links
def test_l37_a_copy_in_use_elsewhere_stays_also_while_the_hooks_are_installed(kata, tmp_path):
    kata.run("--host-dir", str(tmp_path / "one"))
    kata.run("--host-dir", str(tmp_path / "two"))
    _hooks(kata, "--install-hooks", "--yes")
    code, _, _ = _uninstall(kata, "--host-dir", str(tmp_path / "one"))
    assert code == 0 and os.listdir(tmp_path / "one" / SKILLS) == [] and kata.set().is_dir()


@needs_links
def test_l37_a_host_folder_that_is_gone_does_not_keep_the_copy(kata, tmp_path):
    kata.run("--host-dir", str(tmp_path / "one"))
    kata.run("--host-dir", str(tmp_path / "two"))
    shutil.rmtree(tmp_path / "two")
    assert _uninstall(kata, "--host-dir", str(tmp_path / "one"))[0] == 0 and not kata.root.exists()


def test_l4_codex_hooks_need_the_copy_on_disk(kata):
    kata.run()
    shutil.rmtree(kata.set())
    code, _, err = _hooks(kata, "--install-hooks", "--yes")
    assert code == 3 and "--platform codex" in err and not (kata.user / ".codex").exists()


@needs_links
@pytest.mark.parametrize("own_place", [False, True], ids=["default", "host-dir"])
def test_l4_uninstall_waits_until_the_hooks_are_removed(kata, tmp_path, own_place):
    """The hooks run in every Codex session and start files of the copy, so the copy goes last."""
    kata.run("--host-dir", str(tmp_path / "host"))
    place = ("--host-dir", str(tmp_path / "host")) * own_place
    _hooks(kata, "--install-hooks", "--yes", *place)
    before = _tree(kata.root)
    for dry in ((), ("--dry-run",)):
        code, result, _ = _uninstall(kata, "--host-dir", str(tmp_path / "host"), *dry)
        assert code != 0 and result["ok"] is False
        assert result["notes"][0].endswith(" ".join(("--uninstall-hooks --platform codex", *place)) + ".")
    assert _tree(kata.root) == before and (tmp_path / "host" / SKILLS / "kata-loop").exists()
    _hooks(kata, "--uninstall-hooks", "--yes", *place)
    assert _uninstall(kata, "--host-dir", str(tmp_path / "host"))[0] == 0 and not kata.root.exists()
