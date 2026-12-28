"""test_kata_host_settings.py — CG-L2 host-settings render/merge/unmerge engine tests.

Covers (DESIGN .planning/specs/conductor-gauge-wiring/DESIGN.md, freeze-gate F-7):
- render: <repo> placeholder resolution, interpreter path per system and failure without
  one (L44), generic event handling (no hard-coded hook-event list).
- merge: empty settings; the REAL shape of a GSD-style settings file; append-never-
  remove/reorder; idempotent re-merge; stale-kata-entry in-place update; the statusLine
  decision table (set / chained with byte-identical original after ``--`` /
  skipped-ineligible); fail-closed on structurally unusable user data.
- eligibility PIN for the GSD-style command: the forward-slash pattern
  ``"C:/Program Files/nodejs/node.exe" "C:/Users/x/.claude/hooks/gsd-statusline.js"``
  is ELIGIBLE (quotes resolve via shlex; no metacharacters) ⇒ chain-wrapped; the
  backslash variant is INELIGIBLE (backslash is a rejected metachar) ⇒ skipped.
- parity: kata_host_settings.is_chain_eligible is a faithful port of the CA-L1 pin in
  adapters/claude/statusline_chain.py — asserted on a shared vector set AND on the
  metachar/batch constant sets themselves.
- unmerge: exact round-trip back to the original dict; chain unwrap verbatim; kata-set
  statusLine removed.
- I/O shell: BOM'd file reads OK; corrupt JSON fail-closed (BOM-vs-corruption
  distinguishing message, file untouched); timestamped backup BEFORE change; atomic
  write leaves no temp file; re-run idempotency proven.
- kata_install wiring: --install-hooks / --uninstall-hooks / --dry-run / consent
  refusal without --yes; frozen-five existence + unchanged signatures.
- D154 opt-in autoCompactWindow write: parse bounds (G1 ``int().min(1e5).max(1e6)``),
  merge shapes (absent/equal/different existing key), disclosure content
  (absent→N / old→N / already-N + env-var precedence note), --uninstall-hooks
  non-removal + honest note, and BC (flag absent ⇒ merge output byte-identical).
"""

from __future__ import annotations

import copy
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]  # tools/
sys.path.insert(0, str(ROOT))

import kata_host_settings as khs  # noqa: E402
import kata_install  # noqa: E402

REPO_ROOT = ROOT.parent
CHAIN = REPO_ROOT / "adapters" / "claude" / "statusline_chain.py"
REAL_SNIPPET = REPO_ROOT / "adapters" / "claude" / "settings.snippet.json"


def _load_chain_module():
    spec = importlib.util.spec_from_file_location("statusline_chain_mod", CHAIN)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# Fixtures — snippet + GSD-style settings shapes
# --------------------------------------------------------------------------- #

#: Hermetic snippet mirroring the real file's SHAPE (statusLine + hooks events with the
#: <repo> placeholder convention) plus a MADE-UP extra event to prove the renderer and
#: merge engine treat the event list as generic data (another worker adds
#: UserPromptSubmit to the real snippet — nothing here may hard-code the event list).
def _snippet() -> dict:
    return {
        "statusLine": {
            "type": "command",
            "command": 'python "<repo>/adapters/claude/statusline.py"',
            "padding": 1,
            "refreshInterval": 1,
        },
        "hooks": {
            "SessionStart": [
                {
                    "matcher": "compact|resume",
                    "hooks": [
                        {
                            "type": "command",
                            "command": '"<repo>/tools/.venv/Scripts/python.exe" "<repo>/adapters/claude/hooks/kata-sessionstart.py"',
                        }
                    ],
                }
            ],
            "PreCompact": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": '"<repo>/tools/.venv/Scripts/python.exe" "<repo>/adapters/claude/hooks/kata-precompact.py"',
                        }
                    ]
                }
            ],
            "MadeUpFutureEvent": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": '"<repo>/tools/.venv/Scripts/python.exe" "<repo>/adapters/claude/hooks/kata-future.py"',
                        }
                    ]
                }
            ],
        },
    }


FAKE_REPO = Path("C:/fake/KataHarness") if sys.platform == "win32" else Path("/fake/KataHarness")
REPO_POSIX = FAKE_REPO.resolve().as_posix()

#: The GSD-style statusLine command pattern from the task pin — QUOTED, forward slashes.
GSD_CMD = '"C:/Program Files/nodejs/node.exe" "C:/Users/x/.claude/hooks/gsd-statusline.js"'
#: The same command as Windows-native backslash paths.
GSD_CMD_BACKSLASH = (
    '"C:\\Program Files\\nodejs\\node.exe" "C:\\Users\\x\\.claude\\hooks\\gsd-statusline.js"'
)


def _gsd_settings(cmd: str = GSD_CMD) -> dict:
    """The REAL shape of a GSD-style ~/.claude/settings.json (statusLine + own hooks)."""
    return {
        "$schema": "https://json.schemastore.org/claude-code-settings.json",
        "statusLine": {"type": "command", "command": cmd, "padding": 0},
        "hooks": {
            "PostToolUse": [
                {
                    "matcher": "Write|Edit",
                    "hooks": [
                        {
                            "type": "command",
                            "command": 'node "C:/Users/x/.claude/hooks/gsd-check.js"',
                        }
                    ],
                }
            ],
            "SessionStart": [
                {
                    "matcher": "startup",
                    "hooks": [
                        {
                            "type": "command",
                            "command": 'node "C:/Users/x/.claude/hooks/gsd-session.js"',
                        }
                    ],
                }
            ],
        },
        "env": {"GSD_MODE": "1"},
    }


def _stand_in_python(home: Path) -> None:
    """An empty file where this system's tool environment keeps its Python."""
    python = home / khs.venv_python_rel()
    python.parent.mkdir(parents=True)
    python.touch()


@pytest.fixture
def cli_home(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command-line cases install from REPO_ROOT, which needs a Python (L44). They get a
    temporary home with the real Claude adapter, so they do not depend on this checkout."""
    home = tmp_path_factory.mktemp("kata-home")
    shutil.copytree(REPO_ROOT / "adapters" / "claude", home / "adapters" / "claude")
    _stand_in_python(home)
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", home)


def _rendered(venv: bool = True, os_name: str = "nt") -> dict:
    return khs.render_snippet(_snippet(), FAKE_REPO, venv_exists=venv, os_name=os_name)


# --------------------------------------------------------------------------- #
# render_snippet
# --------------------------------------------------------------------------- #
class TestRender:
    def test_venv_present_uses_venv_python(self) -> None:
        r = _rendered(venv=True)
        cmd = r["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        assert cmd == (
            f'"{REPO_POSIX}/tools/.venv/Scripts/python.exe" '
            f'"{REPO_POSIX}/adapters/claude/hooks/kata-sessionstart.py"'
        )

    def test_venv_absent_falls_back_to_bare_python(self) -> None:
        # The fallback is gone on every system (L44): a missing environment fails.
        for os_name in ("nt", "posix"):
            with pytest.raises(khs.HostSettingsError):
                _rendered(venv=False, os_name=os_name)

    def test_bare_python_upgraded_when_venv_present(self) -> None:
        r = _rendered(venv=True)
        assert r["statusLine"]["command"] == (
            f'"{REPO_POSIX}/tools/.venv/Scripts/python.exe" '
            f'"{REPO_POSIX}/adapters/claude/statusline.py"'
        )

    def test_bare_python_kept_when_venv_absent(self) -> None:
        # A bare `python` command is not kept either (L44): it fails like the others.
        with pytest.raises(khs.HostSettingsError):
            khs.render_snippet(
                {"statusLine": _snippet()["statusLine"]}, FAKE_REPO, venv_exists=False, os_name="nt"
            )

    def test_no_placeholder_remains_and_events_generic(self) -> None:
        for os_name in ("nt", "posix"):
            r = _rendered(os_name=os_name)
            assert "<repo>" not in json.dumps(r)
            # EVERY event present in the snippet is rendered — incl. the made-up one
            # (no hard-coded event list anywhere in the renderer).
            assert set(r["hooks"].keys()) == set(_snippet()["hooks"].keys())

    def test_real_snippet_renders_clean(self) -> None:
        snippet = json.loads(REAL_SNIPPET.read_text(encoding="utf-8-sig"))
        for os_name in ("nt", "posix"):
            r = khs.render_snippet(snippet, REPO_ROOT, venv_exists=True, os_name=os_name)
            assert "<repo>" not in json.dumps(r)
            assert set(r["hooks"].keys()) == set(snippet["hooks"].keys())

    def test_default_probe_uses_filesystem(self, tmp_path: Path) -> None:
        # venv_exists=None probes the home folder: without its Python it fails, with it
        # the commands reference that Python and no placeholder survives.
        snippet = json.loads(REAL_SNIPPET.read_text(encoding="utf-8-sig"))
        with pytest.raises(khs.HostSettingsError):
            khs.render_snippet(snippet, tmp_path)
        _stand_in_python(tmp_path)
        r = khs.render_snippet(snippet, tmp_path)
        assert "<repo>" not in json.dumps(r)

    def test_non_string_scalars_preserved(self) -> None:
        r = _rendered(venv=True)
        assert r["statusLine"]["padding"] == 1
        assert r["statusLine"]["refreshInterval"] == 1


# --------------------------------------------------------------------------- #
# is_chain_eligible — GSD pin + parity with the statusline_chain CA-L1 pin
# --------------------------------------------------------------------------- #

#: Shared parity vector set — every class the pin decides on.
PARITY_VECTORS = [
    GSD_CMD,  # the operator's GSD-style command (forward slashes, quoted) — ELIGIBLE
    GSD_CMD_BACKSLASH,  # backslash variant — INELIGIBLE (metachar)
    "python /path/gsd-statusline.js",
    'python "/path with space/gsd.js"',
    "a | b",
    "a && b",
    "a; b",
    "a > out",
    "cat $(x)",
    "echo `x`",
    "node ~/gsd.js",
    "ls *.js",
    "run [a]",
    "run {a,b}",
    "a # c",
    "run !x",
    r"python C:\gsd.js",
    "echo %PATH%",
    "run ^escape",
    "/path/user-status.bat",
    "C:/scripts/STATUS.CMD",
    "legacy.com --flag",
    "python /path/reader.py input.bat",
    'python "unterminated',
    "",
    "   ",
]


class TestEligibility:
    def test_gsd_forward_slash_command_is_ELIGIBLE_pin(self) -> None:
        # THE FIXTURE VERDICT PIN: the GSD-style command with QUOTED FORWARD-SLASH paths
        # contains no shell metacharacter and shlex-parses cleanly ⇒ chain-ELIGIBLE.
        assert khs.is_chain_eligible(GSD_CMD) is True

    def test_gsd_backslash_command_is_INELIGIBLE_pin(self) -> None:
        # The Windows-native backslash form IS a rejected metachar ⇒ INELIGIBLE ⇒ the
        # merge takes the skipped-ineligible leg (statusLine untouched).
        assert khs.is_chain_eligible(GSD_CMD_BACKSLASH) is False

    def test_parity_with_statusline_chain_pin(self) -> None:
        # The faithful-port cross-check (sanctioned leg): identical verdicts on the
        # shared vector set. Divergence in EITHER copy goes RED here.
        chain = _load_chain_module()
        for vec in PARITY_VECTORS:
            assert khs.is_chain_eligible(vec) == chain.is_chain_eligible(vec), vec
        assert khs.is_chain_eligible(None) == chain.is_chain_eligible(None)  # type: ignore[arg-type]

    def test_parity_of_constant_sets(self) -> None:
        chain = _load_chain_module()
        assert khs._SHELL_METACHARS == chain._SHELL_METACHARS
        assert khs._BATCH_EXTENSIONS == chain._BATCH_EXTENSIONS


# --------------------------------------------------------------------------- #
# merge_host_settings
# --------------------------------------------------------------------------- #
class TestMerge:
    def test_merge_into_empty(self) -> None:
        rendered = _rendered()
        merged, report = khs.merge_host_settings({}, rendered)
        assert merged["statusLine"] == rendered["statusLine"]
        for event, entries in rendered["hooks"].items():
            assert merged["hooks"][event] == entries
            assert report["hooks"][event] == ["appended"] * len(entries)
        assert report["statusline"] == "set"

    def test_existing_never_mutated(self) -> None:
        original = _gsd_settings()
        snapshot = copy.deepcopy(original)
        khs.merge_host_settings(original, _rendered())
        assert original == snapshot

    def test_gsd_eligible_statusline_chain_wrapped(self) -> None:
        rendered = _rendered()
        merged, report = khs.merge_host_settings(_gsd_settings(GSD_CMD), rendered)
        assert report["statusline"] == "chained"
        # The DESIGN-pinned wrapper shape:
        assert merged["statusLine"]["command"] == (
            f'"{REPO_POSIX}/tools/.venv/Scripts/python.exe" '
            f'"{REPO_POSIX}/adapters/claude/statusline_chain.py" -- {GSD_CMD}'
        )
        # user's other statusLine keys preserved
        assert merged["statusLine"]["padding"] == 0
        assert merged["statusLine"]["type"] == "command"

    def test_chain_original_byte_identical_after_separator(self) -> None:
        merged, _ = khs.merge_host_settings(_gsd_settings(GSD_CMD), _rendered(venv=True))
        cmd = merged["statusLine"]["command"]
        sep = 'statusline_chain.py" -- '
        idx = cmd.find(sep)
        assert idx != -1
        tail = cmd[idx + len(sep):]
        assert tail == GSD_CMD  # VERBATIM — byte-identical original after `--`

    def test_gsd_backslash_ineligible_skipped_statusline_untouched(self) -> None:
        original = _gsd_settings(GSD_CMD_BACKSLASH)
        merged, report = khs.merge_host_settings(original, _rendered())
        assert report["statusline"] == "skipped-ineligible"
        assert merged["statusLine"] == original["statusLine"]  # untouched
        # hooks are STILL installed on the skip leg (DESIGN: skip statusline, report,
        # still install hooks)
        for event in _rendered()["hooks"]:
            assert any(
                khs._is_kata_entry(e, f"{REPO_POSIX}/adapters/claude/")
                for e in merged["hooks"][event]
            )

    def test_hooks_append_never_remove_or_reorder_user_entries(self) -> None:
        original = _gsd_settings()
        merged, report = khs.merge_host_settings(original, _rendered())
        # user's SessionStart entry keeps index 0; kata's entry appended AFTER it
        assert merged["hooks"]["SessionStart"][0] == original["hooks"]["SessionStart"][0]
        assert len(merged["hooks"]["SessionStart"]) == 2
        assert report["hooks"]["SessionStart"] == ["appended"]
        # user's PostToolUse (an event kata does not own) is byte-untouched
        assert merged["hooks"]["PostToolUse"] == original["hooks"]["PostToolUse"]
        # unrelated top-level keys preserved verbatim
        assert merged["env"] == {"GSD_MODE": "1"}
        assert merged["$schema"] == original["$schema"]

    def test_idempotent_remerge_is_noop(self) -> None:
        rendered = _rendered()
        merged1, _ = khs.merge_host_settings(_gsd_settings(), rendered)
        merged2, report2 = khs.merge_host_settings(merged1, rendered)
        assert merged2 == merged1
        for event in rendered["hooks"]:
            assert set(report2["hooks"][event]) == {"noop"}
        assert report2["statusline"] == "noop"

    def test_stale_kata_entry_updated_in_place_not_duplicated(self) -> None:
        # First merge with one interpreter path, then with another (the settings of an
        # earlier version named the Windows path on macOS): the kata entry is UPDATED in
        # place, never duplicated.
        merged1, _ = khs.merge_host_settings(_gsd_settings(), _rendered(os_name="nt"))
        merged2, report2 = khs.merge_host_settings(merged1, _rendered(os_name="posix"))
        assert len(merged2["hooks"]["SessionStart"]) == 2  # user + ONE kata entry
        assert report2["hooks"]["SessionStart"] == ["updated"]
        kata_cmd = merged2["hooks"]["SessionStart"][1]["hooks"][0]["command"]
        assert kata_cmd.startswith(f'"{REPO_POSIX}/tools/.venv/bin/python" ')

    def test_statusline_absent_gets_kata_default(self) -> None:
        settings = {"hooks": {}}
        merged, report = khs.merge_host_settings(settings, _rendered())
        assert report["statusline"] == "set"
        assert merged["statusLine"] == _rendered()["statusLine"]

    def test_fail_closed_on_non_dict_hooks(self) -> None:
        with pytest.raises(khs.HostSettingsError):
            khs.merge_host_settings({"hooks": []}, _rendered())

    def test_fail_closed_on_non_list_event(self) -> None:
        with pytest.raises(khs.HostSettingsError):
            khs.merge_host_settings({"hooks": {"SessionStart": {}}}, _rendered())


# --------------------------------------------------------------------------- #
# unmerge_host_settings — exact round-trips
# --------------------------------------------------------------------------- #
class TestUnmerge:
    @pytest.mark.parametrize(
        "original",
        [
            {},
            _gsd_settings(GSD_CMD),
            _gsd_settings(GSD_CMD_BACKSLASH),
        ],
        ids=["empty", "gsd-eligible", "gsd-ineligible"],
    )
    def test_roundtrip_returns_original_exactly(self, original: dict) -> None:
        rendered = _rendered()
        merged, _ = khs.merge_host_settings(original, rendered)
        cleaned, _ = khs.unmerge_host_settings(merged, rendered)
        assert cleaned == original

    def test_kata_set_statusline_removed(self) -> None:
        rendered = _rendered()
        merged, _ = khs.merge_host_settings({}, rendered)
        cleaned, report = khs.unmerge_host_settings(merged, rendered)
        assert "statusLine" not in cleaned
        assert report["statusline"] == "removed"

    def test_chain_unwrapped_verbatim(self) -> None:
        rendered = _rendered()
        merged, _ = khs.merge_host_settings(_gsd_settings(GSD_CMD), rendered)
        cleaned, report = khs.unmerge_host_settings(merged, rendered)
        assert report["statusline"] == "unwrapped"
        assert cleaned["statusLine"]["command"] == GSD_CMD  # verbatim original

    def test_user_hooks_preserved(self) -> None:
        original = _gsd_settings()
        rendered = _rendered()
        merged, _ = khs.merge_host_settings(original, rendered)
        cleaned, _ = khs.unmerge_host_settings(merged, rendered)
        assert cleaned["hooks"] == original["hooks"]

    def test_unmerge_on_untouched_settings_is_noop(self) -> None:
        original = _gsd_settings()
        cleaned, report = khs.unmerge_host_settings(original, _rendered())
        assert cleaned == original
        assert report["hooks"] == {}
        assert report["statusline"] is None


# --------------------------------------------------------------------------- #
# I/O shell — strict read, backup, atomic write, idempotent re-run
# --------------------------------------------------------------------------- #
class TestIOShell:
    def _host(self, tmp_path: Path) -> Path:
        host = tmp_path / "claude-host"
        host.mkdir()
        return host

    def _snippet_file(self, tmp_path: Path) -> Path:
        p = tmp_path / "settings.snippet.json"
        p.write_text(json.dumps(_snippet(), indent=2), encoding="utf-8")
        return p

    def _apply(self, tmp_path: Path, host: Path, **kw) -> dict:
        return khs.apply_hooks_change(
            FAKE_REPO,
            host_dir=host,
            snippet_path=self._snippet_file(tmp_path),
            venv_exists=True,
            **kw,
        )

    def test_read_absent_returns_empty(self, tmp_path: Path) -> None:
        assert khs.read_host_settings(tmp_path / "nope.json") == {}

    def test_read_bom_file_ok(self, tmp_path: Path) -> None:
        p = tmp_path / "settings.json"
        p.write_bytes(b"\xef\xbb\xbf" + json.dumps(_gsd_settings()).encode("utf-8"))
        assert khs.read_host_settings(p) == _gsd_settings()

    def test_read_corrupt_no_bom_fail_closed(self, tmp_path: Path) -> None:
        p = tmp_path / "settings.json"
        p.write_bytes(b'{"broken": ')
        with pytest.raises(khs.HostSettingsError) as ei:
            khs.read_host_settings(p)
        assert "no BOM present" in str(ei.value)
        assert p.read_bytes() == b'{"broken": '  # file untouched

    def test_read_corrupt_with_bom_distinguished(self, tmp_path: Path) -> None:
        p = tmp_path / "settings.json"
        p.write_bytes(b"\xef\xbb\xbf" + b'{"broken": ')
        with pytest.raises(khs.HostSettingsError) as ei:
            khs.read_host_settings(p)
        # the error DISTINGUISHES: the BOM was handled — the JSON itself is corrupt
        assert "BOM was present and was handled" in str(ei.value)

    def test_read_non_dict_fail_closed(self, tmp_path: Path) -> None:
        p = tmp_path / "settings.json"
        p.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(khs.HostSettingsError):
            khs.read_host_settings(p)

    def test_apply_creates_settings_and_result_shape(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        result = self._apply(tmp_path, host)
        assert result["ok"] is True and result["changed"] is True
        data = json.loads((host / "settings.json").read_text(encoding="utf-8"))
        assert "statusLine" in data
        for event in _snippet()["hooks"]:
            assert event in data["hooks"]
        assert result["backup"] is None  # fresh file — nothing to back up

    def test_backup_written_before_change_byte_exact(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        original_bytes = json.dumps(_gsd_settings(), indent=4).encode("utf-8")
        (host / "settings.json").write_bytes(original_bytes)
        result = self._apply(tmp_path, host)
        backups = list(host.glob("settings.json.kata-backup-*"))
        assert len(backups) == 1
        assert result["backup"] == str(backups[0])
        assert backups[0].read_bytes() == original_bytes  # byte-exact pre-change copy

    def test_atomic_write_no_temp_left(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        self._apply(tmp_path, host)
        assert list(host.glob("*.kata-tmp")) == []

    def test_rerun_idempotent(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        (host / "settings.json").write_text(json.dumps(_gsd_settings()), encoding="utf-8")
        r1 = self._apply(tmp_path, host)
        after_first = (host / "settings.json").read_bytes()
        r2 = self._apply(tmp_path, host)
        assert r1["changed"] is True
        assert r2["changed"] is False  # no-op reported
        assert (host / "settings.json").read_bytes() == after_first
        # no second backup for a no-op
        assert len(list(host.glob("settings.json.kata-backup-*"))) == 1

    def test_dry_run_writes_nothing(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        original = json.dumps(_gsd_settings()).encode("utf-8")
        (host / "settings.json").write_bytes(original)
        result = self._apply(tmp_path, host, dry_run=True)
        assert result["changed"] is True
        assert result["diff"]  # a real diff is produced for consent
        assert (host / "settings.json").read_bytes() == original
        assert list(host.glob("settings.json.kata-backup-*")) == []

    def test_uninstall_roundtrip_on_disk(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        original = _gsd_settings()
        (host / "settings.json").write_text(json.dumps(original), encoding="utf-8")
        self._apply(tmp_path, host)
        self._apply(tmp_path, host, uninstall=True)
        data = json.loads((host / "settings.json").read_text(encoding="utf-8"))
        assert data == original

    def test_apply_fail_closed_on_corrupt_host_file(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        (host / "settings.json").write_bytes(b"not json at all {")
        with pytest.raises(khs.HostSettingsError):
            self._apply(tmp_path, host)
        assert (host / "settings.json").read_bytes() == b"not json at all {"


# --------------------------------------------------------------------------- #
# kata_install CLI wiring — flags + consent + exit codes (real snippet, real repo)
# --------------------------------------------------------------------------- #
@pytest.mark.usefixtures("cli_home")
class TestInstallCliWiring:
    def _run(self, tmp_path: Path, *extra: str) -> int:
        return kata_install.main(
            [
                "--platform",
                "claude",
                "--home",
                str(REPO_ROOT),
                "--host-dir",
                str(tmp_path),
                *extra,
            ]
        )

    def test_install_hooks_headless_json(self, tmp_path: Path, capsys) -> None:
        rc = self._run(tmp_path, "--install-hooks", "--yes", "--json")
        assert rc == 0
        out = capsys.readouterr()
        result = json.loads(out.out.strip().splitlines()[-1])  # JSON report on stdout
        assert result["ok"] is True and result["changed"] is True
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        real_events = json.loads(REAL_SNIPPET.read_text(encoding="utf-8-sig"))["hooks"]
        for event in real_events:
            assert event in data["hooks"]
        assert "statusLine" in data
        assert "<repo>" not in json.dumps(data)
        # GLOBAL-hooks disclosure went to stderr (human notes) in --json mode
        assert "GLOBAL" in out.err

    def test_install_hooks_dry_run_writes_nothing(self, tmp_path: Path, capsys) -> None:
        rc = self._run(tmp_path, "--install-hooks", "--dry-run", "--yes", "--json")
        assert rc == 0
        assert not (tmp_path / "settings.json").exists()
        result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert result["dryRun"] is True

    def test_the_disclosure_says_which_hook_acts_in_every_repository(self, tmp_path, monkeypatch, capsys):
        """AM-87: the Git guard is not limited to Kata projects, and the text must not say that it is."""
        assert self._run(tmp_path, "--install-hooks", "--dry-run", "--yes") == 0
        printed = "".join(capsys.readouterr())
        assert "in EVERY repository" in printed and "default branch" in printed and "--uninstall-hooks" in printed
        assert "each hook's kata-scope gate" not in printed

    def test_install_hooks_headless_without_yes_refused(self, tmp_path: Path, capsys) -> None:
        # pytest's stdin is not a TTY and --yes is absent ⇒ consent REFUSED, exit 2 USAGE
        rc = self._run(tmp_path, "--install-hooks")
        assert rc == 2
        assert not (tmp_path / "settings.json").exists()
        assert "consent" in capsys.readouterr().err

    def test_auto_compact_window_consent_refused_leaves_settings_byte_identical(
        self, tmp_path: Path, capsys
    ) -> None:
        # Consent-denied path WITH the flag: pre-existing settings must stay byte-identical
        # (adval c-residuals finding 2 — pins the denial leg explicitly for the new key).
        settings_path = tmp_path / "settings.json"
        settings_path.write_text('{"theme": "dark"}', encoding="utf-8")
        before = settings_path.read_bytes()
        rc = self._run(tmp_path, "--install-hooks", "--auto-compact-window", "200000")
        assert rc == 2  # non-TTY, no --yes ⇒ consent refused
        assert settings_path.read_bytes() == before  # byte-identical, key NOT written
        assert "consent" in capsys.readouterr().err

    def test_install_then_uninstall_roundtrip(self, tmp_path: Path) -> None:
        assert self._run(tmp_path, "--install-hooks", "--yes", "--json") == 0
        assert self._run(tmp_path, "--uninstall-hooks", "--yes", "--json") == 0
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert data == {}  # everything kata added was removed exactly

    def test_install_hooks_idempotent_rerun(self, tmp_path: Path, capsys) -> None:
        assert self._run(tmp_path, "--install-hooks", "--yes", "--json") == 0
        first = (tmp_path / "settings.json").read_bytes()
        capsys.readouterr()
        assert self._run(tmp_path, "--install-hooks", "--yes", "--json") == 0
        result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert result["changed"] is False
        assert (tmp_path / "settings.json").read_bytes() == first

    def test_mutually_exclusive_flags_usage_error(self, tmp_path: Path) -> None:
        rc = self._run(tmp_path, "--install-hooks", "--uninstall-hooks", "--yes")
        assert rc == 2

    def test_non_claude_platform_rejected(self, tmp_path: Path) -> None:
        rc = kata_install.main(
            [
                "--platform",
                "kiro",
                "--home",
                str(REPO_ROOT),
                "--host-dir",
                str(tmp_path),
                "--install-hooks",
                "--yes",
            ]
        )
        assert rc == 3

    def test_corrupt_host_settings_exit_5(self, tmp_path: Path, capsys) -> None:
        (tmp_path / "settings.json").write_bytes(b"corrupt {{{")
        rc = self._run(tmp_path, "--install-hooks", "--yes", "--json")
        assert rc == 5  # fail-closed: never guess, never write
        assert (tmp_path / "settings.json").read_bytes() == b"corrupt {{{"
        assert "unparseable" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# D154 — opt-in autoCompactWindow write: parse bounds (pure)
# --------------------------------------------------------------------------- #
class TestAutoCompactParse:
    def test_bounds_inclusive(self) -> None:
        assert khs.parse_auto_compact_window("100000") == 100000
        assert khs.parse_auto_compact_window("1000000") == 1000000
        assert khs.parse_auto_compact_window(200000) == 200000

    @pytest.mark.parametrize("raw", ["99999", "1000001", "0", "-200000"])
    def test_out_of_range_rejected(self, raw: str) -> None:
        with pytest.raises(ValueError) as ei:
            khs.parse_auto_compact_window(raw)
        # G1 schema bounds are NAMED in the error (usage-grade message)
        assert "100000" in str(ei.value) and "1000000" in str(ei.value)

    @pytest.mark.parametrize("raw", ["abc", "2.5", "", "1e5", None, True, 200000.0])
    def test_non_int_rejected(self, raw) -> None:
        with pytest.raises(ValueError):
            khs.parse_auto_compact_window(raw)

    def test_schema_bound_constants_pin_g1(self) -> None:
        # GROUNDING-CLAUDE §G1: int().min(1e5).max(1e6)
        assert khs.AUTO_COMPACT_WINDOW_MIN == 100_000
        assert khs.AUTO_COMPACT_WINDOW_MAX == 1_000_000


# --------------------------------------------------------------------------- #
# D154 — autoCompactWindow merge shapes (pure core)
# --------------------------------------------------------------------------- #
class TestAutoCompactMerge:
    def test_absent_key_set(self) -> None:
        merged, report = khs.merge_host_settings(
            _gsd_settings(), _rendered(), auto_compact_window=200000
        )
        assert merged["autoCompactWindow"] == 200000
        assert report["autoCompactWindow"] == {"action": "set", "old": None, "new": 200000}

    def test_different_value_updated_visibly_never_silently(self) -> None:
        existing = _gsd_settings()
        existing["autoCompactWindow"] = 150000
        merged, report = khs.merge_host_settings(
            existing, _rendered(), auto_compact_window=200000
        )
        assert merged["autoCompactWindow"] == 200000
        # the OLD value travels in the report so the disclosure can show old -> new
        assert report["autoCompactWindow"] == {"action": "updated", "old": 150000, "new": 200000}
        assert existing["autoCompactWindow"] == 150000  # input never mutated

    def test_equal_value_noop(self) -> None:
        existing = _gsd_settings()
        existing["autoCompactWindow"] = 200000
        merged, report = khs.merge_host_settings(
            existing, _rendered(), auto_compact_window=200000
        )
        assert merged["autoCompactWindow"] == 200000
        assert report["autoCompactWindow"] == {"action": "noop", "old": 200000, "new": 200000}

    @pytest.mark.parametrize("bad", [99999, 1000001, "abc"])
    def test_out_of_range_or_non_int_fail_closed(self, bad) -> None:
        with pytest.raises(khs.HostSettingsError):
            khs.merge_host_settings(_gsd_settings(), _rendered(), auto_compact_window=bad)

    def test_flag_absent_merge_output_byte_identical_bc(self) -> None:
        existing = _gsd_settings()
        m_default, r_default = khs.merge_host_settings(existing, _rendered())
        m_none, r_none = khs.merge_host_settings(existing, _rendered(), auto_compact_window=None)
        # byte-identical including key ORDER (json.dumps preserves insertion order)
        assert json.dumps(m_default) == json.dumps(m_none)
        assert r_default == r_none
        assert "autoCompactWindow" not in m_default
        assert set(r_default) == {"hooks", "statusline"}  # report shape unchanged


# --------------------------------------------------------------------------- #
# D154 — uninstall never removes autoCompactWindow (scalar carries no kata marker)
# --------------------------------------------------------------------------- #
class TestAutoCompactUnmerge:
    def test_key_left_in_place_and_reported(self) -> None:
        merged, _ = khs.merge_host_settings(
            _gsd_settings(), _rendered(), auto_compact_window=200000
        )
        cleaned, report = khs.unmerge_host_settings(merged, _rendered())
        assert cleaned["autoCompactWindow"] == 200000  # NOT removed
        assert report["autoCompactWindow"] == {"action": "left-in-place", "value": 200000}

    def test_no_key_no_report_entry_bc(self) -> None:
        merged, _ = khs.merge_host_settings(_gsd_settings(), _rendered())
        cleaned, report = khs.unmerge_host_settings(merged, _rendered())
        assert "autoCompactWindow" not in report
        assert "autoCompactWindow" not in cleaned


# --------------------------------------------------------------------------- #
# D154 — I/O shell: same backup-first atomic flow carries the key
# --------------------------------------------------------------------------- #
class TestAutoCompactApply:
    def _host(self, tmp_path: Path) -> Path:
        host = tmp_path / "claude-host"
        host.mkdir()
        return host

    def _snippet_file(self, tmp_path: Path) -> Path:
        p = tmp_path / "settings.snippet.json"
        p.write_text(json.dumps(_snippet(), indent=2), encoding="utf-8")
        return p

    def _apply(self, tmp_path: Path, host: Path, **kw) -> dict:
        return khs.apply_hooks_change(
            FAKE_REPO,
            host_dir=host,
            snippet_path=self._snippet_file(tmp_path),
            venv_exists=True,
            **kw,
        )

    def test_apply_writes_key_with_backup_and_diff(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        original_bytes = json.dumps(_gsd_settings(), indent=2).encode("utf-8")
        (host / "settings.json").write_bytes(original_bytes)
        result = self._apply(tmp_path, host, auto_compact_window=250000)
        data = json.loads((host / "settings.json").read_text(encoding="utf-8"))
        assert data["autoCompactWindow"] == 250000
        assert result["report"]["autoCompactWindow"]["action"] == "set"
        assert '"autoCompactWindow": 250000' in result["diff"]
        backups = list(host.glob("settings.json.kata-backup-*"))
        assert len(backups) == 1
        assert backups[0].read_bytes() == original_bytes  # backup BEFORE the change

    def test_apply_dry_run_key_in_diff_nothing_written(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        original = json.dumps(_gsd_settings()).encode("utf-8")
        (host / "settings.json").write_bytes(original)
        result = self._apply(tmp_path, host, dry_run=True, auto_compact_window=250000)
        assert '"autoCompactWindow": 250000' in result["diff"]
        assert (host / "settings.json").read_bytes() == original
        assert list(host.glob("settings.json.kata-backup-*")) == []

    def test_apply_uninstall_never_removes_key(self, tmp_path: Path) -> None:
        host = self._host(tmp_path)
        self._apply(tmp_path, host, auto_compact_window=250000)
        result = self._apply(tmp_path, host, uninstall=True)
        data = json.loads((host / "settings.json").read_text(encoding="utf-8"))
        assert data == {"autoCompactWindow": 250000}  # hooks gone, key stays
        assert result["report"]["autoCompactWindow"] == {
            "action": "left-in-place",
            "value": 250000,
        }


# --------------------------------------------------------------------------- #
# D154 — kata_install CLI wiring: flag validation, disclosure, uninstall note, BC
# --------------------------------------------------------------------------- #
@pytest.mark.usefixtures("cli_home")
class TestAutoCompactCliWiring:
    def _run(self, tmp_path: Path, *extra: str) -> int:
        return kata_install.main(
            [
                "--platform",
                "claude",
                "--home",
                str(REPO_ROOT),
                "--host-dir",
                str(tmp_path),
                *extra,
            ]
        )

    def test_flag_without_install_hooks_usage_error(self, tmp_path: Path, capsys) -> None:
        rc = self._run(tmp_path, "--auto-compact-window", "200000", "--yes")
        assert rc == 2  # USAGE
        assert not (tmp_path / "settings.json").exists()
        assert "--install-hooks" in capsys.readouterr().err

    def test_flag_with_uninstall_hooks_usage_error(self, tmp_path: Path, capsys) -> None:
        rc = self._run(
            tmp_path, "--uninstall-hooks", "--auto-compact-window", "200000", "--yes"
        )
        assert rc == 2  # USAGE — valid ONLY together with --install-hooks
        assert not (tmp_path / "settings.json").exists()

    @pytest.mark.parametrize("bad", ["abc", "2.5", "", "99999", "1000001"])
    def test_flag_non_int_or_out_of_range_usage_error(
        self, tmp_path: Path, bad: str, capsys
    ) -> None:
        rc = self._run(
            tmp_path, "--install-hooks", "--auto-compact-window", bad, "--yes"
        )
        assert rc == 2  # USAGE
        assert not (tmp_path / "settings.json").exists()
        assert "auto-compact-window" in capsys.readouterr().err.casefold().replace("_", "-")

    def test_install_with_window_writes_key_and_hooks(self, tmp_path: Path, capsys) -> None:
        rc = self._run(
            tmp_path, "--install-hooks", "--auto-compact-window", "200000", "--yes", "--json"
        )
        assert rc == 0
        out = capsys.readouterr()
        result = json.loads(out.out.strip().splitlines()[-1])
        assert result["ok"] is True and result["changed"] is True
        assert result["report"]["autoCompactWindow"]["action"] == "set"
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert data["autoCompactWindow"] == 200000
        real_events = json.loads(REAL_SNIPPET.read_text(encoding="utf-8-sig"))["hooks"]
        for event in real_events:
            assert event in data["hooks"]  # the hooks merge still fully happens

    def test_disclosure_absent_to_new(self, tmp_path: Path, capsys) -> None:
        rc = self._run(
            tmp_path,
            "--install-hooks",
            "--auto-compact-window",
            "200000",
            "--dry-run",
            "--yes",
            "--json",
        )
        assert rc == 0
        assert "autoCompactWindow: absent -> 200000" in capsys.readouterr().err
        assert not (tmp_path / "settings.json").exists()  # dry-run wrote nothing

    def test_disclosure_old_to_new_and_write_proceeds(self, tmp_path: Path, capsys) -> None:
        (tmp_path / "settings.json").write_text(
            json.dumps({"autoCompactWindow": 150000}), encoding="utf-8"
        )
        rc = self._run(
            tmp_path, "--install-hooks", "--auto-compact-window", "200000", "--yes", "--json"
        )
        assert rc == 0
        assert "autoCompactWindow: 150000 -> 200000" in capsys.readouterr().err
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert data["autoCompactWindow"] == 200000  # overwrite proceeded under consent

    def test_disclosure_already_no_change(self, tmp_path: Path, capsys) -> None:
        assert (
            self._run(
                tmp_path,
                "--install-hooks",
                "--auto-compact-window",
                "200000",
                "--yes",
                "--json",
            )
            == 0
        )
        capsys.readouterr()
        rc = self._run(
            tmp_path, "--install-hooks", "--auto-compact-window", "200000", "--yes", "--json"
        )
        assert rc == 0
        out = capsys.readouterr()
        assert "autoCompactWindow: already 200000 (no change)" in out.err
        result = json.loads(out.out.strip().splitlines()[-1])
        assert result["changed"] is False

    def test_env_var_note_emitted_when_set(self, tmp_path: Path, capsys, monkeypatch) -> None:
        monkeypatch.setenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "300000")
        rc = self._run(
            tmp_path,
            "--install-hooks",
            "--auto-compact-window",
            "200000",
            "--dry-run",
            "--yes",
            "--json",
        )
        assert rc == 0  # never blocks
        err = capsys.readouterr().err
        assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" in err
        assert "precedence" in err

    def test_env_var_note_absent_when_unset(self, tmp_path: Path, capsys, monkeypatch) -> None:
        monkeypatch.delenv("CLAUDE_CODE_AUTO_COMPACT_WINDOW", raising=False)
        rc = self._run(
            tmp_path,
            "--install-hooks",
            "--auto-compact-window",
            "200000",
            "--dry-run",
            "--yes",
            "--json",
        )
        assert rc == 0
        assert "CLAUDE_CODE_AUTO_COMPACT_WINDOW" not in capsys.readouterr().err

    def test_uninstall_leaves_key_and_prints_honest_note(self, tmp_path: Path, capsys) -> None:
        assert (
            self._run(
                tmp_path,
                "--install-hooks",
                "--auto-compact-window",
                "200000",
                "--yes",
                "--json",
            )
            == 0
        )
        capsys.readouterr()
        assert self._run(tmp_path, "--uninstall-hooks", "--yes", "--json") == 0
        err = capsys.readouterr().err
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert data == {"autoCompactWindow": 200000}  # hooks removed, key NOT removed
        assert "autoCompactWindow" in err  # one honest note names the key
        assert "--auto-compact-window" in err  # ... and its possible kata origin
        assert "backup" in err  # ... and the restore path

    def test_uninstall_without_key_prints_no_note_bc(self, tmp_path: Path, capsys) -> None:
        assert self._run(tmp_path, "--install-hooks", "--yes", "--json") == 0
        capsys.readouterr()
        assert self._run(tmp_path, "--uninstall-hooks", "--yes", "--json") == 0
        assert "autoCompactWindow" not in capsys.readouterr().err

    def test_no_flag_report_and_settings_free_of_key_bc(self, tmp_path: Path, capsys) -> None:
        rc = self._run(tmp_path, "--install-hooks", "--yes", "--json")
        assert rc == 0
        out = capsys.readouterr()
        result = json.loads(out.out.strip().splitlines()[-1])
        assert "autoCompactWindow" not in result["report"]
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert "autoCompactWindow" not in data
        assert "autoCompactWindow" not in out.err  # no disclosure line without the flag


# --------------------------------------------------------------------------- #
# Frozen-five pin — the engine functions exist with unchanged signatures
# --------------------------------------------------------------------------- #
class TestFrozenFivePin:
    #: parameter-name/default pins for the five BYTE-FROZEN kata_install engine fns
    EXPECTED_PARAMS = {
        "_flat_link_skills": ["home", "host_dir", "skills_subdir"],
        "_link_or_copy": ["src_dir", "dst_dir"],
        "install": ["platform", "harness_home", "host_dir"],
        "copy_project": ["src", "dest", "overwrite"],
        "confirm_platform": ["platform", "runner", "home"],
    }
    EXPECTED_DEFAULTS = {
        "_flat_link_skills": {"skills_subdir": "skills"},
        "install": {"harness_home": None, "host_dir": None},
        "copy_project": {"overwrite": False},
        "confirm_platform": {"runner": None, "home": None},
    }

    @pytest.mark.parametrize("name", sorted(EXPECTED_PARAMS))
    def test_function_exists_with_unchanged_signature(self, name: str) -> None:
        fn = getattr(kata_install, name)
        sig = inspect.signature(fn)
        assert list(sig.parameters) == self.EXPECTED_PARAMS[name]
        for pname, default in self.EXPECTED_DEFAULTS.get(name, {}).items():
            assert sig.parameters[pname].default == default


# --------------------------------------------------------------------------- #
# L44 — the hook Python: one path per system, and no fallback
# --------------------------------------------------------------------------- #
class TestHookPython:
    def test_venv_python_rel_per_system(self) -> None:
        assert khs.venv_python_rel("nt") == "tools/.venv/Scripts/python.exe"
        assert khs.venv_python_rel("posix") == "tools/.venv/bin/python"
        assert khs.venv_python_rel() == khs.venv_python_rel(os.name)

    def test_a9_1_no_windows_path_in_text_rendered_for_macos(self) -> None:
        snippet = json.loads(REAL_SNIPPET.read_text(encoding="utf-8-sig"))
        rendered = khs.render_snippet(snippet, FAKE_REPO, venv_exists=True, os_name="posix")
        assert "Scripts/python.exe" not in json.dumps(rendered)
        commands = [rendered["statusLine"]["command"]] + [
            hook["command"] for entries in rendered["hooks"].values() for e in entries for hook in e["hooks"]
        ]
        assert len(commands) == 5
        for command in commands:
            assert command.startswith(f'"{REPO_POSIX}/tools/.venv/bin/python" "{REPO_POSIX}/adapters/claude/')

    @pytest.mark.parametrize("dry_run", [False, True])
    def test_a9_2_missing_python_fails_with_the_exact_command(self, tmp_path: Path, dry_run: bool) -> None:
        host = tmp_path / "host"
        home = tmp_path / "home"
        with pytest.raises(khs.HostSettingsError) as caught:
            khs.apply_hooks_change(home, host_dir=host, snippet_path=REAL_SNIPPET, dry_run=dry_run)
        command = f'uv sync --frozen --project "{home.resolve().as_posix()}/tools"'
        assert command in str(caught.value)
        assert not host.exists()

    def test_a9_2_command_line_prints_the_command_and_writes_nothing(self, tmp_path: Path, capsys) -> None:
        home, host = tmp_path / "home", tmp_path / "host"
        shutil.copytree(REPO_ROOT / "adapters" / "claude", home / "adapters" / "claude")
        host.mkdir()
        (host / "settings.json").write_bytes(b'{"theme": "dark"}')
        argv = ["--platform", "claude", "--home", str(home), "--host-dir", str(host)]
        assert kata_install.main([*argv, "--install-hooks", "--yes"]) == 5
        assert f'uv sync --frozen --project "{home.resolve().as_posix()}/tools"' in capsys.readouterr().err
        assert [p.name for p in host.iterdir()] == ["settings.json"]
        assert (host / "settings.json").read_bytes() == b'{"theme": "dark"}'

    def test_a9_2_uninstall_works_when_the_python_is_gone(self, tmp_path: Path) -> None:
        home, host = tmp_path / "home", tmp_path / "host"
        home.mkdir()
        host.mkdir()
        (host / "settings.json").write_text(json.dumps(_gsd_settings()), encoding="utf-8")
        _stand_in_python(home)
        khs.apply_hooks_change(home, host_dir=host, snippet_path=REAL_SNIPPET)
        shutil.rmtree(home / "tools")
        result = khs.apply_hooks_change(home, host_dir=host, snippet_path=REAL_SNIPPET, uninstall=True)
        assert result["changed"] is True
        assert khs.read_host_settings(host / "settings.json") == _gsd_settings()


@pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
class TestInstalledHooksRun:
    """A9.1: render, install into a temporary folder, run each real command with a real payload."""

    @pytest.fixture
    def installed(self, tmp_path: Path):
        home = tmp_path / "kata home"  # the space proves that the paths are quoted
        shutil.copytree(REPO_ROOT / "adapters" / "claude", home / "adapters" / "claude")
        (home / "tools").mkdir()
        for module in ROOT.glob("*.py"):
            shutil.copy2(module, home / "tools")
        (home / "tools" / ".venv").symlink_to(sys.prefix, target_is_directory=True)
        host = tmp_path / "host"
        khs.apply_hooks_change(home, host_dir=host)
        settings = khs.read_host_settings(host / "settings.json")

        repo = tmp_path / "project"
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid")):
            subprocess.run(["git", "config", key, value], cwd=repo, check=True)
        (repo / ".kata").mkdir()
        (repo / ".kata" / "board.md").write_text("# board\nCLAIM t1\n", encoding="utf-8")
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        user = tmp_path / "user"
        user.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=str(user), TMPDIR=str(scratch), PYTHONDONTWRITEBYTECODE="1")

        def run(command: str, payload: dict) -> str:
            payload = {"session_id": "sess-1", "cwd": str(repo), **payload}
            done = subprocess.run(
                ["/bin/sh", "-c", command], input=json.dumps(payload), capture_output=True, text=True,
                cwd=repo, env=env, timeout=60,
            )
            assert (done.returncode, done.stderr) == (0, "")
            return done.stdout

        def hook(event: str, **payload) -> str:
            (entry,) = settings["hooks"][event]
            (handler,) = entry["hooks"]
            return run(handler["command"], {"hook_event_name": event, **payload})

        return SimpleNamespace(settings=settings, repo=repo, scratch=scratch, run=run, hook=hook)

    def test_a9_1_every_installed_hook_is_covered(self, installed) -> None:
        assert set(installed.settings["hooks"]) == {
            "SessionStart", "PreCompact", "PreToolUse", "UserPromptSubmit",
        }

    def test_a9_1_session_start(self, installed) -> None:
        out = json.loads(installed.hook("SessionStart", source="compact"))
        assert "kata-orient" in out["hookSpecificOutput"]["additionalContext"]

    def test_a9_1_pre_compact(self, installed) -> None:
        out = json.loads(installed.hook("PreCompact", trigger="auto"))
        assert "refs/kata/trail" in out["custom_instructions"]
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "refs/kata/trail"],
            cwd=installed.repo, check=True, capture_output=True,
        )

    def test_a9_1_git_guard(self, installed) -> None:
        payload = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        out = json.loads(installed.hook("PreToolUse", **payload))
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a9_1_status_line_then_gauge_check(self, installed) -> None:
        """The status line writes the figures that the gauge hook reads."""
        window = {"remaining_percentage": 20, "total_tokens": 200000}
        installed.run(installed.settings["statusLine"]["command"], {"context_window": window})
        assert (installed.scratch / "kata-ctx-sess-1.json").is_file()
        out = json.loads(installed.hook("UserPromptSubmit", prompt="go on"))
        assert "[KATA CONTEXT GAUGE]" in out["hookSpecificOutput"]["additionalContext"]


# --------------------------------------------------------------------------- #
# L4 — Codex: hooks.json, everything inside the installed set
# --------------------------------------------------------------------------- #

#: Made-up snippet in the form that the Codex adapter uses: `<set>` is the installed set.
CODEX_SNIPPET = {
    "hooks": {
        "SessionStart": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": '"<set>/venv/bin/python" -B "<set>/adapters/codex/hooks/kata-sessionstart.py"',
                    }
                ]
            }
        ],
        "PreCompact": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": '"<set>/venv/bin/python" -B "<set>/adapters/codex/hooks/kata-precompact.py"',
                    }
                ]
            }
        ],
    }
}

FOREIGN_CODEX_HOOKS = {
    "hooks": {
        "SessionStart": [{"hooks": [{"type": "command", "command": "/opt/adapters/codex/hooks/mine.sh"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "notify"}]}],
    }
}


def _codex_set(root: Path, commit: str, os_name: str = os.name, snippet: dict = CODEX_SNIPPET) -> Path:
    """A stand-in for ``<install-root>/sets/codex-<commit>/``."""
    codex_set = root / "sets" / f"codex-{commit}"
    adapter = codex_set / "adapters" / "codex"
    adapter.mkdir(parents=True)
    (adapter / "hooks.snippet.json").write_text(json.dumps(snippet), encoding="utf-8")
    python = codex_set / ("venv/Scripts/python.exe" if os_name == "nt" else "venv/bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    return codex_set


class TestCodexPlatform:
    @pytest.mark.parametrize(
        ("os_name", "python"), [("posix", "venv/bin/python"), ("nt", "venv/Scripts/python.exe")]
    )
    def test_l4_scripts_and_python_are_inside_the_set(self, tmp_path: Path, os_name: str, python: str) -> None:
        codex_set = _codex_set(tmp_path, "aaa", os_name)
        host = tmp_path / "codex-home"
        result = khs.apply_hooks_change(codex_set, host_dir=host, platform="codex", os_name=os_name)
        assert result["path"] == str(host.resolve() / "hooks.json")
        base = codex_set.resolve().as_posix()
        written = khs.read_host_settings(host / "hooks.json")
        assert list(written) == ["hooks"]
        for event, script in (("SessionStart", "kata-sessionstart.py"), ("PreCompact", "kata-precompact.py")):
            assert [h["command"] for h in written["hooks"][event][0]["hooks"]] == [
                f'"{base}/{python}" -B "{base}/adapters/codex/hooks/{script}"'
            ]
        assert not (host / "settings.json").exists()

    def test_l4_default_file_follows_codex_home(self, tmp_path: Path, monkeypatch) -> None:
        codex_set = _codex_set(tmp_path, "aaa")
        monkeypatch.setattr(Path, "home", lambda: tmp_path / "user")
        monkeypatch.setenv("CODEX_HOME", str(tmp_path / "elsewhere"))
        khs.apply_hooks_change(codex_set, platform="codex")
        assert (tmp_path / "elsewhere" / "hooks.json").is_file()
        monkeypatch.delenv("CODEX_HOME")
        khs.apply_hooks_change(codex_set, platform="codex")
        assert (tmp_path / "user" / ".codex" / "hooks.json").is_file()

    def test_l4_foreign_entries_are_kept_and_uninstall_restores_the_file(self, tmp_path: Path) -> None:
        host = tmp_path / "codex-home"
        host.mkdir()
        original = json.dumps(FOREIGN_CODEX_HOOKS)
        (host / "hooks.json").write_text(original, encoding="utf-8")
        codex_set = _codex_set(tmp_path, "aaa")
        result = khs.apply_hooks_change(codex_set, host_dir=host, platform="codex")
        assert Path(result["backup"]).read_text(encoding="utf-8") == original
        merged = khs.read_host_settings(host / "hooks.json")
        assert merged["hooks"]["SessionStart"][0] == FOREIGN_CODEX_HOOKS["hooks"]["SessionStart"][0]
        assert merged["hooks"]["Stop"] == FOREIGN_CODEX_HOOKS["hooks"]["Stop"]
        assert len(merged["hooks"]["SessionStart"]) == 2
        shutil.rmtree(codex_set / "venv")
        khs.apply_hooks_change(codex_set, host_dir=host, platform="codex", uninstall=True)
        assert khs.read_host_settings(host / "hooks.json") == FOREIGN_CODEX_HOOKS

    def test_l4_entries_of_an_earlier_set_are_replaced_and_removed(self, tmp_path: Path) -> None:
        """Each commit has its own set folder, so an update must find the entries of the last one."""
        host = tmp_path / "codex-home"
        old, new = _codex_set(tmp_path, "aaa"), _codex_set(tmp_path, "bbb")
        khs.apply_hooks_change(old, host_dir=host, platform="codex")
        result = khs.apply_hooks_change(new, host_dir=host, platform="codex")
        assert result["report"]["hooks"] == {"SessionStart": ["updated"], "PreCompact": ["updated"]}
        text = (host / "hooks.json").read_text(encoding="utf-8")
        assert "codex-bbb" in text and "codex-aaa" not in text
        khs.apply_hooks_change(old, host_dir=host, platform="codex", uninstall=True)
        assert khs.read_host_settings(host / "hooks.json") == {}

    def test_l4_no_status_line_even_if_the_snippet_has_one(self, tmp_path: Path) -> None:
        line = {"type": "command", "command": 'python "<set>/adapters/codex/statusline.py"'}
        codex_set = _codex_set(tmp_path, "aaa", snippet={**CODEX_SNIPPET, "statusLine": line})
        khs.apply_hooks_change(codex_set, host_dir=tmp_path / "h", platform="codex")
        assert list(khs.read_host_settings(tmp_path / "h" / "hooks.json")) == ["hooks"]

    def test_l4_missing_python_fails_before_writing(self, tmp_path: Path) -> None:
        codex_set = _codex_set(tmp_path, "aaa")
        shutil.rmtree(codex_set / "venv")
        with pytest.raises(khs.HostSettingsError, match="--platform codex"):
            khs.apply_hooks_change(codex_set, host_dir=tmp_path / "h", platform="codex")
        assert not (tmp_path / "h").exists()

    def test_l4_a_leftover_placeholder_is_refused(self, tmp_path: Path) -> None:
        bad = json.loads(json.dumps(CODEX_SNIPPET).replace("<set>/adapters", "<repo>/adapters"))
        codex_set = _codex_set(tmp_path, "aaa", snippet=bad)
        with pytest.raises(khs.HostSettingsError, match="<repo>"):
            khs.apply_hooks_change(codex_set, host_dir=tmp_path / "h", platform="codex")
        assert not (tmp_path / "h").exists()

    def test_l4_the_claude_window_setting_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(khs.HostSettingsError, match="autoCompactWindow"):
            khs.apply_hooks_change(
                _codex_set(tmp_path, "aaa"), host_dir=tmp_path / "h", platform="codex",
                auto_compact_window=200000,
            )
        assert not (tmp_path / "h").exists()

    def test_an_unknown_platform_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="kiro"):
            khs.apply_hooks_change(tmp_path, host_dir=tmp_path / "h", platform="kiro")
        assert not (tmp_path / "h").exists()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
