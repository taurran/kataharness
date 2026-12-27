"""Tests for install_set.py: Kata's installed copy and the check of installed skill files (DESIGN L30, L31, L37)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import krun_testkit
import pytest

import install_set
import kata_install
import krun_env

_REPO = Path(__file__).resolve().parents[2]
COMMIT, OTHER = "a" * 40, "b" * 40
SKILLS = Path(".agents", "skills")

needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv not found")
needs_links = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return root


def _source(root: Path) -> Path:
    """The exported files of a small Kata."""
    return _write(root, {
        "tools/krun.py": "print('krun')\n",
        "tools/kata_install.py": "",
        "tools/scripts/run.sh": "#!/bin/sh\n",
        "tools/pyproject.toml": "[project]\nname = 'sample'\nversion = '0'\n",
        "tools/uv.lock": "",
        "tools/tests/test_x.py": "",
        "adapters/codex/BINDINGS.md": "bindings\n",
        "protocol/state.md": "state\n",
        "docs/DESIGN.md": "design\n",
        "AGENTS.md": "agents\n",
        "README.md": "not in a set\n",
        "skills/plan/kata-one/SKILL.md": "one, see ../kata-base/RUBRIC.md\n",
        "skills/plan/kata-base/RUBRIC.md": "rubric\n",
        "skills/plan/kata-base/resources/more.md": "more\n",
        "modules/closeout/kata-two/SKILL.md": "two\n",
    })


class FakeUv:
    """Stands in for ``uv sync``: makes an environment, or fails."""

    def __init__(self, exit: int = 0, err: str = "", make: bool = True, timed_out: bool = False) -> None:
        self.exit, self.err, self.make, self.timed_out, self.calls = exit, err, make, timed_out, []

    def __call__(self, argv, *, cwd, env, timeout, stdin=None):
        self.calls.append((list(argv), dict(env)))
        venv = Path(env["UV_PROJECT_ENVIRONMENT"])
        _write(venv, {"pyvenv.cfg": "home = /base/bin\nversion_info = 3.13\n", "lib/yaml.py": "yaml\n"})
        if self.make:
            _write(venv, {str(install_set.set_python("").relative_to("venv")): "python\n"})
        return krun_env.Completed(tuple(argv), self.exit, "", self.err, self.timed_out)


@pytest.fixture
def uv_path(tmp_path: Path) -> str:
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / ("uv.exe" if os.name == "nt" else "uv")
    program.write_text("", encoding="utf-8")
    program.chmod(0o755)
    return str(folder)


@pytest.fixture
def make(tmp_path: Path, uv_path: str):
    """``make(commit=..., uv=..., ...)`` builds a set from the small Kata with a stand-in for uv."""
    source = _source(tmp_path / "source")

    def build(commit=COMMIT, platform="codex", uv=None, environ=None, temp_dirs=(), source=source, **more):
        deps = krun_testkit.make_deps(
            run=uv or FakeUv(), environ={"PATH": uv_path, **(environ or {})}, temp_dirs=temp_dirs
        )
        return install_set.build(source, commit, platform, "/tools/python", tmp_path / "root", deps=deps, **more)

    build.source, build.root = source, Path(os.path.realpath(tmp_path)) / "root"
    return build


def _codes(set_path: Path) -> dict[str, tuple[str, ...]]:
    return {problem.code: problem.items for problem in install_set.verify(set_path)}


# --------------------------------------------------------------------------- #
# Building
# --------------------------------------------------------------------------- #


def test_l30_the_set_holds_what_the_platform_needs_and_nothing_else(make) -> None:
    _write(make.source, {"tools/__pycache__/x.pyc": "", "tools/.venv/pyvenv.cfg": "", "docs/.kata/board.md": ""})
    codex, claude = make(), make(platform="claude")
    assert codex == make.root / "sets" / f"codex-{COMMIT}"
    assert sorted(os.listdir(codex)) == [
        "AGENTS.md", "adapters", "docs", "kata-set.json", "modules", "protocol", "skills", "tools", "venv"]
    assert sorted(os.listdir(claude)) == [
        "AGENTS.md", "adapters", "docs", "kata-set.json", "protocol", "tools", "venv"]
    assert sorted(os.listdir(codex / "tools")) == ["kata_install.py", "krun.py", "pyproject.toml", "scripts", "uv.lock"]
    assert os.listdir(codex / "docs") == ["DESIGN.md"]
    assert _codes(codex) == _codes(claude) == {}


def test_l30_the_record_names_commit_python_and_every_file(make) -> None:
    built = make()
    text = (built / "kata-set.json").read_text(encoding="utf-8")
    record = json.loads(text)
    assert text == json.dumps(record, sort_keys=True, indent=2) + "\n"
    files = {p.relative_to(built).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in built.rglob("*") if p.is_file() and p.name != "kata-set.json"}
    assert record == {"schema": 1, "commit": COMMIT, "platform": "codex",
                      "python": {"version": "3.13", "base": "/base/bin"}, "files": files}
    assert "venv/lib/yaml.py" in files


def test_l30_current_json_names_the_set_of_each_platform(make) -> None:
    codex = make()
    claude = make(OTHER, platform="claude")
    current = json.loads((make.root / "current.json").read_text(encoding="utf-8"))
    assert current == install_set.read_current(make.root)
    assert sorted(current) == ["claude", "codex"]
    assert current["claude"]["path"] == str(claude)
    assert current["codex"] == {
        "commit": COMMIT, "path": str(codex), "python": str(install_set.set_python(codex)), "programDirs": [],
        "manifestSha256": hashlib.sha256((codex / "kata-set.json").read_bytes()).hexdigest(),
    }


def test_l30_uv_is_called_as_registered_and_without_other_settings(make) -> None:
    uv = FakeUv()
    make(uv=uv, environ={"UV_OFFLINE": "1", "UV_CACHE_DIR": "/c", "UV_INDEX_URL": "x", "UV_NO_SYNC": "1",
                         "PYTHONPATH": "x", "VIRTUAL_ENV": "x", "HOME": "/h"})
    (argv, env), = uv.calls
    assert argv[1:] == ["sync", "--frozen", "--no-dev", "--project", str(Path(os.path.realpath(make.source), "tools")),
                        "--python", "/tools/python"]
    assert Path(argv[0]).is_absolute()
    assert Path(env.pop("UV_PROJECT_ENVIRONMENT")).name == "venv"
    del env["PATH"]
    assert env == {"HOME": "/h", "UV_OFFLINE": "1", "UV_CACHE_DIR": "/c", "UV_LINK_MODE": "copy", "UV_NO_CONFIG": "1",
                   "UV_COMPILE_BYTECODE": "0"}


@pytest.mark.parametrize(("uv", "words"), [
    (FakeUv(exit=1, err="Failed to download `rich==15.0.0`"), "rich==15.0.0"),
    (FakeUv(exit=124, timed_out=True), "too long"),
    (FakeUv(make=False), "no Python"),
])
def test_l30_a_failed_environment_leaves_nothing(make, uv, words) -> None:
    with pytest.raises(install_set.SetError, match=words):
        make(uv=uv)
    assert os.listdir(make.root / "sets") == []
    assert not (make.root / "current.json").exists()


def test_l30_a_crash_leaves_no_folder_with_the_final_name_and_keeps_the_old_set(make, monkeypatch) -> None:
    old = make()
    before = (make.root / "current.json").read_bytes()

    def crash(*args):
        assert not (make.root / "sets" / f"codex-{OTHER}").exists()
        raise KeyboardInterrupt

    monkeypatch.setattr(install_set, "_write_json", crash)
    with pytest.raises(KeyboardInterrupt):
        make(OTHER)
    assert os.listdir(make.root / "sets") == [old.name]
    assert (make.root / "current.json").read_bytes() == before
    assert _codes(old) == {}


def test_l30_an_intact_set_is_used_again(make) -> None:
    built = make()
    inode = built.stat().st_ino
    uv = FakeUv()
    assert make(uv=uv) == built
    assert uv.calls == [] and built.stat().st_ino == inode


def test_l30_a_damaged_set_is_replaced_as_a_whole(make) -> None:
    built = make()
    (built / "tools" / "krun.py").write_text("changed", encoding="utf-8")
    inode = built.stat().st_ino
    assert make() == built
    assert _codes(built) == {} and built.stat().st_ino != inode
    assert os.listdir(make.root / "sets") == [built.name]


def test_l30_a_damaged_set_stays_when_its_replacement_fails(make, monkeypatch) -> None:
    built = make()
    (built / "tools" / "krun.py").write_text("changed", encoding="utf-8")
    real = os.rename

    def rename(a, b):
        if Path(a).name.startswith(".building-"):
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(install_set.os, "rename", rename)
    with pytest.raises(PermissionError):
        make()
    assert (built / "tools" / "krun.py").read_text(encoding="utf-8") == "changed"
    assert os.listdir(make.root / "sets") == [built.name]


@pytest.mark.parametrize("commit", ["", None, "unknown", "abc123", "../" + "a" * 37, "A" * 40, COMMIT + "\n"])
def test_l30_only_a_full_commit_id_names_a_set(make, commit) -> None:
    with pytest.raises(install_set.SetError, match="commit"):
        make(commit)
    assert not make.root.exists()


def test_l30_an_unknown_platform_is_refused(make) -> None:
    with pytest.raises(install_set.SetError, match="kiro"):
        make(platform="kiro")


def test_l30_an_incomplete_source_is_refused(make) -> None:
    shutil.rmtree(make.source / "protocol")
    with pytest.raises(install_set.SetError, match="protocol"):
        make()


@needs_links
@pytest.mark.parametrize("rel", ["docs/link", "adapters", "AGENTS.md"])
def test_a8_7_a_link_in_the_source_is_refused(make, tmp_path, rel) -> None:
    outside = _write(tmp_path / "outside", {"file": "private\n"})
    place = make.source / rel
    shutil.rmtree(place) if place.is_dir() else place.unlink(missing_ok=True)
    place.symlink_to(outside if rel != "AGENTS.md" else outside / "file")
    with pytest.raises(install_set.SetError, match=rel):
        make()


def test_l30_a_workspace_above_the_source_is_refused(make, tmp_path) -> None:
    """uv would then take the packages from that folder's lockfile."""
    _write(tmp_path, {"pyproject.toml": "[project]\nname = 'x'\n"})
    make()
    _write(tmp_path, {"pyproject.toml": "[tool.uv.workspace]\nmembers = ['source/tools']\n"})
    with pytest.raises(install_set.SetError, match="workspace"):
        make(OTHER)


def test_l30_uv_is_not_taken_from_a_temporary_or_relative_folder(make, uv_path) -> None:
    with pytest.raises(install_set.SetError, match="uv was not found"):
        make(temp_dirs=(Path(uv_path),))
    with pytest.raises(install_set.SetError, match="uv was not found"):
        make(environ={"PATH": "bin"})
    uv = FakeUv()
    make(uv=uv, environ={"PATH": os.pathsep.join(["bin", "", uv_path])})
    assert uv.calls[0][1]["PATH"] == uv_path


def test_l30_an_unreadable_current_json_stops_before_anything_is_built(make) -> None:
    _write(make.root, {"current.json": "[]"})
    with pytest.raises(install_set.SetError, match="current.json"):
        make()
    assert not (make.root / "sets").exists()


def test_l31_program_dirs_are_kept_until_new_ones_are_given(make, tmp_path) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()

    def recorded():
        return install_set.read_current(make.root)["codex"]["programDirs"]

    make(program_dirs=[one, one])
    assert recorded() == [str(one)]
    make(OTHER)
    assert recorded() == [str(one)]
    make(OTHER, program_dirs=[two])
    assert recorded() == [str(two)]
    make(OTHER, program_dirs=[])
    assert recorded() == []


def test_l31_a_relative_missing_or_temporary_program_dir_is_refused(make, tmp_path) -> None:
    temporary = tmp_path / "temporary"
    (temporary / "bin").mkdir(parents=True)
    for folder, words in ((".", "full path"), (tmp_path / "none", "full path"), (temporary / "bin", "temporary")):
        with pytest.raises(install_set.SetError, match=words):
            make(program_dirs=[folder], temp_dirs=(temporary,))
    assert not make.root.exists()


# --------------------------------------------------------------------------- #
# Checking a set
# --------------------------------------------------------------------------- #


def test_a8_5_one_changed_added_or_removed_file_is_reported(make) -> None:
    built = make()
    place = built / "protocol" / "state.md"
    place.write_text("other\n", encoding="utf-8")
    assert _codes(built) == {"file-changed": ("protocol/state.md",)}
    place.unlink()
    assert _codes(built) == {"file-missing": ("protocol/state.md",)}
    _write(built, {"protocol/state.md": "state\n", "tools/json.py": ""})
    assert _codes(built) == {"file-added": ("tools/json.py",)}


@needs_links
def test_a8_5_a_file_or_folder_replaced_by_a_link_is_reported(make, tmp_path) -> None:
    built = make()
    copy = tmp_path / "copy"
    shutil.copytree(built / "docs", copy)
    shutil.rmtree(built / "docs")
    (built / "docs").symlink_to(copy)
    assert _codes(built) == {"file-added": ("docs",), "file-missing": ("docs/DESIGN.md",)}
    (built / "docs").unlink()
    shutil.copytree(copy, built / "docs")
    (built / "docs" / "DESIGN.md").unlink()
    (built / "docs" / "DESIGN.md").symlink_to(copy / "DESIGN.md")
    assert _codes(built) == {"file-changed": ("docs/DESIGN.md",)}


def test_l30_a_changed_record_is_reported(make) -> None:
    """Someone who changes a file and its hash still does not match current.json."""
    built = make()
    (built / "AGENTS.md").write_text("other\n", encoding="utf-8")
    record = json.loads((built / "kata-set.json").read_text(encoding="utf-8"))
    record["files"]["AGENTS.md"] = hashlib.sha256((built / "AGENTS.md").read_bytes()).hexdigest()
    (built / "kata-set.json").write_text(json.dumps(record), encoding="utf-8")
    assert _codes(built) == {"record-changed": ("kata-set.json",)}


def test_l30_an_older_set_is_checked_by_its_own_record(make) -> None:
    old = make()
    _write(make.source, {"AGENTS.md": "newer\n"})
    make(OTHER)
    assert _codes(old) == {}


def test_l30_folder_and_record_must_name_the_same_commit(make) -> None:
    built = make()
    moved = built.with_name(f"codex-{OTHER}")
    built.rename(moved)
    assert _codes(moved) == {"set-mismatch": (moved.name,)}


@pytest.mark.parametrize("text", [None, "{", "[]", "{}", '{"files": {}}'])
def test_l30_a_set_without_a_usable_record_is_reported(make, text) -> None:
    built = make()
    (built / "kata-set.json").unlink()
    if text is not None:
        _write(built, {"kata-set.json": text})
    assert list(_codes(built)) == ["set-unreadable"]
    assert list(_codes(built.parent / "none")) == ["set-unreadable"]


@needs_links
def test_l30_a_python_that_is_gone_is_reported_and_put_right(make, tmp_path) -> None:
    """The link is as recorded, but the Python it leads to was removed."""
    base = _write(tmp_path / "base", {"python": ""}) / "python"

    class Linked(FakeUv):
        def __call__(self, argv, *, cwd, env, timeout, stdin=None):
            done = super().__call__(argv, cwd=cwd, env=env, timeout=timeout)
            python = Path(env["UV_PROJECT_ENVIRONMENT"], "bin", "python")
            python.unlink()
            python.symlink_to(base)
            return done

    built = make(uv=Linked())
    assert _codes(built) == {}
    base.unlink()
    assert _codes(built) == {"python-missing": (str(built / "venv/bin/python"),)}
    make()
    assert _codes(built) == {}


# --------------------------------------------------------------------------- #
# With the real uv, offline
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def real(tmp_path_factory) -> Path:
    if shutil.which("uv") is None:
        pytest.skip("uv not found")
    root = tmp_path_factory.mktemp("real")
    deps = krun_testkit.make_deps(environ={**os.environ, "UV_OFFLINE": "1"})
    return install_set.build(_REPO, COMMIT, "codex", sys.executable, root / "install", deps=deps)


def _python(set_path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([install_set.set_python(set_path), "-B", *args], capture_output=True, text=True, check=False)


def test_l30_the_sets_python_has_katas_packages_and_no_test_tool(real) -> None:
    done = _python(real, "-I", "-c", "import yaml, rich, tree_sitter, tree_sitter_python, tree_sitter_typescript; print(yaml.__file__)")
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()).is_relative_to(real / "venv")
    assert "No module named 'pytest'" in _python(real, "-I", "-c", "import pytest").stderr
    assert install_set.verify(real) == []


def test_a8_7_every_file_outside_the_environment_comes_from_the_source(real) -> None:
    record = json.loads((real / "kata-set.json").read_text(encoding="utf-8"))
    own = [rel for rel in record["files"] if not rel.startswith("venv/")]
    assert all((real / rel).read_bytes() == (_REPO / rel).read_bytes() for rel in own)
    assert not any(rel.startswith("tools/tests/") or "__pycache__" in rel for rel in record["files"])
    assert {"adapters/codex/BINDINGS.md", "adapters/codex/hooks.snippet.json", "tools/install_set.py"} <= set(own)


def test_a8_7_an_edit_of_another_folder_does_not_reach_the_set(make, tmp_path) -> None:
    checkout = shutil.copytree(make.source, tmp_path / "checkout")
    (checkout / "AGENTS.md").write_text("uncommitted\n", encoding="utf-8")
    assert (make() / "AGENTS.md").read_text(encoding="utf-8") == "agents\n"


@needs_uv
def test_l30_a_package_that_is_not_in_the_cache_is_named(tmp_path) -> None:
    deps = krun_testkit.make_deps(
        environ={**os.environ, "UV_OFFLINE": "1", "UV_CACHE_DIR": str(tmp_path / "empty")})
    with pytest.raises(install_set.SetError, match=r"tree-sitter|rich|pyyaml|pygments|markdown-it-py|mdurl"):
        install_set.build(_REPO, COMMIT, "codex", sys.executable, tmp_path / "install", deps=deps)
    assert os.listdir(tmp_path / "install" / "sets") == []


# --------------------------------------------------------------------------- #
# Installed skill files (L37)
# --------------------------------------------------------------------------- #


def _install(set_path: Path, home: Path, *, copies: bool = False) -> None:
    """What the installer does: link or copy every skill and shared folder, then record."""
    for folder in [*kata_install.iter_skill_dirs(set_path), *kata_install.iter_shared_base_dirs(set_path)]:
        place = home / SKILLS / folder.name
        place.parent.mkdir(parents=True, exist_ok=True)
        if place.is_symlink():
            place.unlink()
        elif place.exists():
            shutil.rmtree(place)
        if copies:
            shutil.copytree(folder, place)
            (place / ".kata-managed").write_text("", encoding="utf-8")
        else:
            place.symlink_to(folder, target_is_directory=True)
    install_set.record_host_files("codex", home, set_path)


def _found(home: Path, set_path: Path, **more) -> dict[str, str]:
    skills = Path(os.path.realpath(home)) / SKILLS
    return {Path(f.path).relative_to(skills).as_posix(): f.kind
            for f in install_set.check_host_files("codex", home, set_path, **more)}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "home"


KINDS = [pytest.param(False, marks=needs_links, id="links"), pytest.param(True, id="copies")]


@pytest.mark.parametrize("copies", KINDS)
def test_a8_3_an_install_as_recorded_has_no_finding(make, home, copies) -> None:
    built = make()
    _install(built, home, copies=copies)
    assert _found(home, built) == {}


@pytest.mark.parametrize("copies", KINDS)
def test_a8_3_an_altered_file_is_found(make, home, copies) -> None:
    built = make()
    _install(built, home, copies=copies)
    (home / SKILLS / "kata-one" / "SKILL.md").write_text("changed\n", encoding="utf-8")
    (home / SKILLS / "kata-two" / "extra.md").write_text("new\n", encoding="utf-8")
    (home / SKILLS / "kata-base" / "RUBRIC.md").unlink()
    assert _found(home, built) == {
        "kata-one/SKILL.md": "altered", "kata-two/extra.md": "altered", "kata-base/RUBRIC.md": "missing"}


@needs_links
def test_a8_3_a_link_into_a_damaged_set_is_followed_by_name(make, home) -> None:
    """Without kata-one nothing refers to the shared folder any more, and its own folder is gone."""
    built = make()
    _install(built, home)
    shutil.rmtree(built / "skills" / "plan" / "kata-one")
    assert _found(home, built) == {"kata-one/SKILL.md": "missing"}
    (home / SKILLS / "kata-base").unlink()
    assert _found(home, built) == {"kata-one/SKILL.md": "missing", "kata-base": "missing"}


def test_a8_3_a_missing_entry_is_found(make, home) -> None:
    built = make()
    assert _found(home, built) == {"kata-base": "missing", "kata-one": "missing", "kata-two": "missing"}
    _install(built, home, copies=True)
    shutil.rmtree(home / SKILLS / "kata-one")
    assert _found(home, built) == {"kata-one": "missing"}


def test_a8_3_a_foreign_folder_or_file_is_found_and_other_names_are_not_looked_at(make, home) -> None:
    built = make()
    _install(built, home, copies=True)
    (home / SKILLS / "kata-one" / ".kata-managed").unlink()
    shutil.rmtree(home / SKILLS / "kata-two")
    (home / SKILLS / "kata-two").write_text("a file\n", encoding="utf-8")
    _write(home / SKILLS / "my-own", {"SKILL.md": "mine\n"})
    assert _found(home, built) == {"kata-one": "foreign", "kata-two": "foreign"}


@needs_links
def test_a8_3_a_link_that_leads_elsewhere_is_foreign_or_stale(make, home, tmp_path) -> None:
    built, old = make(), make(OTHER)
    _install(built, home)
    skills = home / SKILLS
    checkout = _source(tmp_path / "checkout")
    lookalike = _write(tmp_path / "other", {"skills/plan/kata-one/SKILL.md": "mine\n"})

    def lead(target: Path) -> str | None:
        (skills / "kata-one").unlink()
        (skills / "kata-one").symlink_to(target)
        return _found(home, built).get("kata-one")

    assert lead(old / "skills/plan/kata-one") == "stale"
    assert lead(checkout / "skills/plan/kata-one") == "stale"
    assert lead(tmp_path / "gone/skills/plan/kata-one") == "stale"
    assert lead(tmp_path / "gone/kata-one") == "foreign"
    assert lead(lookalike / "skills/plan/kata-one") == "foreign"
    assert lead(checkout / "skills/plan/kata-base") == "foreign"
    assert lead(built / "skills/plan/kata-one") is None


@pytest.mark.parametrize("copies", KINDS)
def test_a8_3_entries_of_an_earlier_commit_are_stale(make, home, copies) -> None:
    old = make()
    _install(old, home, copies=copies)
    _write(make.source, {"skills/plan/kata-one/SKILL.md": "one, newer, see ../kata-base/RUBRIC.md\n"})
    shutil.rmtree(make.source / "modules" / "closeout" / "kata-two")
    (make.source / "modules" / "closeout").mkdir(exist_ok=True)
    _write(make.source, {"modules/closeout/note.md": ""})
    new = make(OTHER)
    # A copy with the same content is no finding. A skill that the new commit no longer has is.
    unchanged = {} if copies else {"kata-base": "stale"}
    assert _found(home, new) == {"kata-one": "stale", "kata-two": "stale", **unchanged}
    if copies:
        (home / SKILLS / "kata-one" / "SKILL.md").write_text("mine\n", encoding="utf-8")
        assert _found(home, new)["kata-one/SKILL.md"] == "altered"
        shutil.rmtree(home / SKILLS / "kata-two")
    else:
        (home / SKILLS / "kata-two").unlink()
    assert not any(name.startswith("kata-two") for name in _found(home, new))


def test_a8_3_an_altered_copy_of_an_earlier_commit_names_only_the_altered_file(make, home) -> None:
    _install(make(), home, copies=True)
    _write(make.source, {"skills/plan/kata-base/resources/more.md": "newer\n"})
    _write(home / SKILLS / "kata-base", {"RUBRIC.md": "mine\n"})
    assert _found(home, make(OTHER)) == {"kata-base/RUBRIC.md": "altered"}


def test_l37_recording_an_incomplete_install_does_not_hide_it(make, home) -> None:
    built = make()
    _install(built, home, copies=True)
    shutil.rmtree(home / SKILLS / "kata-one")
    install_set.record_host_files("codex", home, built)
    assert _found(home, built) == {"kata-one": "missing"}


def test_a8_3_a_copy_without_a_record_is_compared_with_the_set(make, home) -> None:
    built = make()
    _install(built, home, copies=True)
    (make.root / "host-codex.json").unlink()
    assert _found(home, built) == {}
    (home / SKILLS / "kata-one" / "SKILL.md").write_text("changed\n", encoding="utf-8")
    assert _found(home, built) == {"kata-one/SKILL.md": "altered"}


def test_a8_4_an_overlay_that_was_recorded_is_no_finding(make, home) -> None:
    built = make()
    _install(built, home, copies=True)
    overlay = _write(home / SKILLS / "kata-one", {"SKILL.md": "with overlay\n", ".kata-overlay-materialized": ""})
    install_set.record_host_files("codex", home, built)
    assert _found(home, built) == {}
    # On an update the overlay is Kata's own work from the last install, not an alteration.
    assert _found(home, make(OTHER)) == {"kata-one": "stale"}
    (overlay / "SKILL.md").write_text("then changed\n", encoding="utf-8")
    assert _found(home, built) == {"kata-one/SKILL.md": "altered"}


def test_l37_the_record_belongs_to_one_host_folder(make, home, tmp_path) -> None:
    built = make()
    _install(built, home, copies=True)
    record = json.loads((make.root / "host-codex.json").read_text(encoding="utf-8"))
    assert record["commit"] == COMMIT and record["hostDir"] == os.path.realpath(home)
    assert sorted(record["files"]) == [
        "kata-base/RUBRIC.md", "kata-base/resources/more.md", "kata-one/SKILL.md", "kata-two/SKILL.md"]
    second = tmp_path / "second"
    shutil.copytree(home, second)
    (second / SKILLS / "kata-one" / "SKILL.md").write_text("overlay\n", encoding="utf-8")
    install_set.record_host_files("codex", second, built)
    assert _found(second, built) == {}
    assert _found(home, built) == {}


def test_l37_line_endings_count_except_on_windows(make, home) -> None:
    built = make()
    _install(built, home, copies=True)
    place = home / SKILLS / "kata-one" / "SKILL.md"
    data = place.read_bytes()
    install_set.record_host_files("codex", home, built, os_name="nt")
    place.write_bytes(data.replace(b"\n", b"\r\n"))
    assert _found(home, built, os_name="nt") == {}
    install_set.record_host_files("codex", home, built, os_name="posix")
    place.write_bytes(data)
    assert _found(home, built, os_name="posix") == {"kata-one/SKILL.md": "altered"}
    # A binary file is compared as it is.
    (home / SKILLS / "kata-one" / "data").write_bytes(b"\0\n")
    install_set.record_host_files("codex", home, built, os_name="nt")
    (home / SKILLS / "kata-one" / "data").write_bytes(b"\0\r\n")
    assert _found(home, built, os_name="nt") == {"kata-one/data": "altered"}


def test_l37_checking_changes_nothing(make, home) -> None:
    built = make()
    install_set.check_host_files("codex", home, built)
    assert not home.exists() and not (make.root / "host-codex.json").exists()


def test_l37_only_codex_has_this_check(make, home) -> None:
    built = make()
    for call in (install_set.check_host_files, install_set.record_host_files):
        with pytest.raises(ValueError, match="claude"):
            call("claude", home, built)


@needs_links
def test_a8_3_the_real_skills_and_the_four_shared_folders_are_covered(real, home) -> None:
    _install(real, home)
    assert _found(home, real) == {}
    missing = _found(home.parent / "empty", real)
    assert {"kata-grill", "kata-plan", "kata-review", "kata-diagnose", "kata-loop"} <= set(missing)
    names = {folder.name for folder in kata_install.iter_skill_dirs(_REPO)}
    assert names <= set(missing) and set(missing.values()) == {"missing"}
