"""Finding the Codex app's program, and installing for every host that is here (codex-host-parity DESIGN AM-116)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import codex_app
import kata_install as ki

MAC = codex_app._MAC[0]


@pytest.fixture(autouse=True)
def no_path(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))


def program(folder: Path, name: str = "codex.exe" if os.name == "nt" else "codex") -> str:
    folder.mkdir(parents=True)
    (folder / name).write_text("", encoding="utf-8")
    (folder / name).chmod(0o755)
    return str(folder)


def test_the_app_is_found_on_macos(tmp_path):
    assert codex_app.folder("darwin", [tmp_path]) is None
    place = program(tmp_path / MAC, "codex")
    assert codex_app.folder("darwin", [tmp_path / "none", tmp_path]) == place
    assert codex_app.folder("linux", [tmp_path]) is None


def test_the_newest_app_of_the_store_is_found_on_windows(tmp_path):
    for version in ("1", "2"):
        program(tmp_path / version / "app" / "resources", "codex.exe")
    found = codex_app.folder("win32", packages=lambda: [str(tmp_path / "1"), str(tmp_path / "2")])
    assert found == str(tmp_path / "2" / "app" / "resources")
    assert codex_app.folder("win32", packages=list) is None


def test_windows_is_asked_with_a_fixed_command_and_its_own_modules(monkeypatch):
    calls = []

    def run(argv, **options):
        calls.append((argv, options))
        return subprocess.CompletedProcess(argv, 0, "C:\\one\n\nC:\\two\n", "")
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("PSModulePath", "of another PowerShell")
    assert codex_app._windows_packages() == ["C:\\one", "C:\\two"]
    argv, options = calls[0]
    assert os.path.isabs(argv[0].replace("C:\\", "/")) and argv[-1] == codex_app._ASK and "shell" not in options
    assert "PSMODULEPATH" not in {name.upper() for name in options["env"]} and options["timeout"] == codex_app._TIMEOUT
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: (_ for _ in ()).throw(FileNotFoundError()))
    assert codex_app._windows_packages() == []


@pytest.mark.skipif(os.name != "nt", reason="asks Windows")
def test_the_real_windows_answers_without_an_error():
    assert all(os.path.isdir(place) for place in codex_app._windows_packages())


def test_the_folder_of_the_app_is_recorded_only_when_codex_is_not_found_without_it(tmp_path):
    app, other, own = program(tmp_path / "app"), str(tmp_path), program(tmp_path / "own")
    assert codex_app.program_dirs("codex", [], lambda: app) == [app]
    assert codex_app.program_dirs("codex", [other], lambda: app) == [other, app]
    for recorded in ([app], [own], [other, own]):
        assert codex_app.program_dirs("codex", recorded, lambda: app) is None
    assert codex_app.program_dirs("codex", [], lambda: app, path=own) is None
    assert codex_app.program_dirs("codex", [], lambda: None) is None


def test_only_a_folder_of_the_app_is_replaced(tmp_path):
    store = tmp_path / "WindowsApps"
    old, new, gone = program(store / "1"), program(store / "2"), str(tmp_path / "gone")
    for platform in ("codex", "claude"):
        assert codex_app.program_dirs(platform, [str(tmp_path / MAC)], lambda: new) == [new]
        assert codex_app.program_dirs(platform, [gone, str(store / "0")], lambda: new, path=program(tmp_path / platform)) == [gone, new]
        assert codex_app.program_dirs(platform, [old], lambda: new) == [new]
        assert codex_app.program_dirs(platform, [new], lambda: new) is None
        for place in (gone, old, str(store / "0")):  # krun refuses with the name of a folder that is gone
            assert codex_app.program_dirs(platform, [place], lambda: None) is None
    assert codex_app.program_dirs("claude", [gone], lambda: new) is None
    assert codex_app.program_dirs("codex", [], lambda: new, path=old) == [new]  # a placeholder on PATH is no program


def test_claude_code_does_not_get_a_folder_that_nobody_gave(tmp_path):
    def never() -> None:
        raise AssertionError("asked for the app")
    assert codex_app.program_dirs("claude", [], never) is None
    assert codex_app.program_dirs("claude", [str(tmp_path)], never) is None


# --- every host that is here --------------------------------------------------


@pytest.fixture
def user(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "user"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setattr(codex_app, "folder", lambda: None)
    return home


def test_the_hosts_that_are_here(user, monkeypatch):
    assert ki._hosts_here() == ["claude"]
    (user / ".codex").mkdir()
    assert ki._hosts_here() == ["codex"]
    (user / ".claude").mkdir()
    assert ki._hosts_here() == ["claude", "codex"]
    (user / ".codex").rmdir()
    monkeypatch.setattr(codex_app, "folder", lambda: "app")
    assert ki._hosts_here() == ["claude", "codex"]


def test_all_installs_each_host_and_says_what_came_of_it(user, monkeypatch, capsys):
    main, calls = ki.main, []
    results = {"claude": (0, {"ok": True, "set": "x"}), "codex": (5, {"ok": False, "findings": [{"kind": "altered", "path": "p"}]})}

    def one(argv):
        calls.append(argv)
        code, result = results[argv[-2]]
        print("NOTE: a file was skipped\n" + json.dumps(result))
        return code
    monkeypatch.setattr(ki, "_hosts_here", lambda: ["codex", "claude"])
    monkeypatch.setattr(ki, "main", one)
    assert main(["--platform", "all", "--git-sha", "a"]) == 5
    assert calls == [["--platform", "all", "--git-sha", "a", "--platform", name, "--json"] for name in ("codex", "claude")]
    out, err = capsys.readouterr()
    assert "Codex: NOT INSTALLED" in out and "Claude Code: installed" in out and "altered: p" in err and "{" not in out and "NOTE: a file" in err
    results["codex"] = (0, {"ok": True})
    assert main(["--platform", "all"]) == 0
    results["claude"] = (0, {"ok": True, "set": None})  # the skills without krun
    assert main(["--platform", "all"]) == 0 and "skills installed, but not the command krun" in capsys.readouterr().out


@pytest.mark.parametrize("option", ["--confirm", "--uninstall", "--install-hooks", "--uninstall-hooks", "--json", "--dry-run", "--host-dir=x", "--target-dir=x"])
def test_all_is_only_for_installing(user, capsys, option):
    assert ki.main(["--platform", "ALL", option]) == 2
    assert "needs one platform" in capsys.readouterr().err and list(user.iterdir()) == []
