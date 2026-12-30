"""Package installs, and where a check's Python loads the project's modules from (codex-host-parity DESIGN L28, L29, L23).

For the installs, npm and uv are a recorded runner that writes what they would write. Two tests start the real programs,
offline and with a home folder of their own; no test downloads anything. For the modules, the environments are real
ones, made with ``venv`` and without any package. ``codex`` is a recorded runner that confines nothing, except in the
``codex_local`` tests.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import venv
from argparse import Namespace
from pathlib import Path

import krun_runkit
import krun_testkit as kit
import pytest

import krun_env
import krun_packages
import krun_record
import package_links
from krun_env import Completed, Question, Refusal
from krun_packages import base_pythons, import_origins, op_install_packages

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

#: A source-folder project. Every file leaves a mark when it is imported.
MARKED = "import os\nopen(os.environ['KATA_TEST_MARK'], 'a').write(__file__ + '\\n')\n"
PROJECT = {"pyproject.toml": "[project]\nname = 'sample'\n", "src/pkg/__init__.py": MARKED, "src/pkg/part.py": MARKED,
           "src/single.py": MARKED}


class Runner:
    """Answers like ``codex`` and runs what stands after ``--`` without a sandbox. ``answer`` replaces that result."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.answer: Completed | None = None

    def __call__(self, argv, **options) -> Completed:
        argv = list(argv)
        if argv[1:] == ["--version"]:
            return Completed(tuple(argv), 0, "codex-cli 1.0\n", "")
        if "--probe" in argv:
            return Completed(tuple(argv), 0, json.dumps(kit.PROBE_PASS), "")
        self.commands.append(argv)
        return self.answer or krun_env.run(argv[argv.index("--") + 1:], **options)


class Project:
    """A main checkout with a ``.venv``, a worktree of it, and the environment of a check there."""

    def __init__(self, base: Path, files: dict[str, str], deps: krun_env.Deps, runner: Runner | None = None) -> None:
        made = krun_runkit.make_run(base, files=files, deps=deps, worktree=True)
        self.main, self.run, self.runner = made.repo, made.run, runner
        self.root = Path(made.run.record["integration"]["path"])
        self.mark = base / "imported.txt"
        self.environment = self.main / ".venv"
        venv.create(self.environment, with_pip=False, symlinks=os.name != "nt")
        self.site = next(self.environment.rglob("site-packages"))

    def install(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            put(self.site / name, text)

    def editable(self, folder: str = "src") -> None:
        """What an editable install leaves behind (P68)."""
        self.install({"_sample.pth": f"{self.main / folder}\n"})

    def env(self, **changes: str | None) -> dict[str, str]:
        env = krun_env.check_env(self.run.record, self.root, {"kind": "pytest", "cwd": "."}, environ=self.run.deps.environ)
        env["KATA_TEST_MARK"] = str(self.mark)
        return {name: value for name, value in {**env, **changes}.items() if value is not None}

    def problems(self, **changes: str | None) -> list[krun_env.Problem]:
        found = import_origins(self.run, self.root, self.env(**changes), deps=self.run.deps)
        assert not self.mark.exists(), f"imported: {self.mark.read_text(encoding='utf-8')}"
        return found

    def found(self, **changes: str | None) -> dict[str, tuple[str, str]]:
        """Module -> (code, place)."""
        return {problem.items[0]: (problem.code, problem.items[1]) for problem in self.problems(**changes)}


def put(place: Path, text: str = "") -> Path:
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(text, encoding="utf-8")
    return place


@pytest.fixture
def make(tmp_path):
    def build(files: dict[str, str] = PROJECT) -> Project:
        program = put(tmp_path / "bin" / ("codex.exe" if os.name == "nt" else "codex"), "never started\n")
        program.chmod(0o755)
        runner = Runner()
        environ = {"PATH": str(program.parent)}
        if os.name == "nt":
            environ["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        return Project(tmp_path, dict(files), kit.make_deps(run=runner, environ=environ), runner)

    return build


# --------------------------------------------------------------------------- #
# The editable install of P68
# --------------------------------------------------------------------------- #


def test_p68_an_editable_install_is_reported_only_when_the_source_folder_is_not_first(make):
    project = make()
    project.editable()
    assert project.problems() == []
    problems = project.problems(PYTHONPATH=None)
    assert [(problem.code, problem.items) for problem in problems] == [
        ("origin-outside", ("pkg", str(project.main / "src" / "pkg" / "__init__.py"))),
        ("origin-outside", ("single", str(project.main / "src" / "single.py"))),
    ]
    for problem in problems:
        assert all(text in problem.message for text in (*problem.items, str(project.root)))


def test_p68_a_source_folder_after_the_main_checkouts_is_reported(make):
    project = make()
    first = os.pathsep.join([str(project.main / "src"), str(project.root / "src")])
    assert set(project.found(PYTHONPATH=first)) == {"pkg", "single"}


def test_l29_a_pth_file_that_puts_the_main_checkout_first_is_reported(make):
    project = make()
    project.install({"_first.pth": f"import sys; sys.path.insert(0, {str(project.main / 'src')!r})\n"})
    assert project.found()["pkg"] == ("origin-outside", str(project.main / "src" / "pkg" / "__init__.py"))


@pytest.mark.parametrize(("position", "wrong"), [("0", True), ("len(sys.meta_path)", False)])
def test_l29_an_editable_install_with_its_own_finder(make, position, wrong):
    """Some build tools install a finder. One that stands before Python's own wins over every source folder."""
    project = make()
    package = project.main / "src" / "pkg"
    project.install({"_sample.pth": "import _sample_finder\n", "_sample_finder.py": (
        "import sys\nfrom importlib.util import spec_from_file_location\n"
        "class Finder:\n    @staticmethod\n    def find_spec(name, path=None, target=None):\n"
        f"        if name == 'pkg':\n            return spec_from_file_location(name, {str(package / '__init__.py')!r},"
        f" submodule_search_locations=[{str(package)!r}])\n"
        f"sys.meta_path.insert({position}, Finder)\n"
    )})
    expected = {"pkg": ("origin-outside", str(package / "__init__.py"))}
    assert project.found() == (expected if wrong else {})
    assert project.found(PYTHONPATH=None)["pkg"] == expected["pkg"]


def test_l29_an_installed_copy_is_reported(make):
    project = make()
    project.install({"pkg/__init__.py": ""})
    assert project.problems() == []
    assert project.found(PYTHONPATH=None)["pkg"] == ("origin-outside", str(project.site / "pkg" / "__init__.py"))


def test_l29_a_finder_that_names_no_file_is_reported(make):
    project = make()
    project.install({"_odd.pth": "import _odd\n", "_odd.py": (
        "import sys\nfrom importlib.machinery import ModuleSpec\n"
        "class Old: pass\n"
        "class Odd:\n    @staticmethod\n    def find_spec(name, path=None, target=None):\n"
        "        return ModuleSpec(name, None) if name == 'single' else None\n"
        "sys.meta_path[:0] = [Old, Odd]\n"
    )})
    assert project.found() == {"single": ("origin-outside", "an unnamed loader")}


# --------------------------------------------------------------------------- #
# Nothing of the project is imported, and nothing runs outside the sandbox
# --------------------------------------------------------------------------- #


def test_l29_nothing_of_the_project_is_imported_while_the_environment_starts(make):
    """Python itself would import all of these from the source folders."""
    files = {**PROJECT, "src/sitecustomize.py": MARKED, "src/json.py": MARKED, "src/ast.py": MARKED}
    project = make(files)
    project.editable()
    project.install({"_z.pth": "import json, ast\n", "_zz.pth": "import pkg\n"})
    assert project.problems() == []
    # ``sitecustomize`` and what a .pth file imported are not taken for the project's modules.
    assert set(project.found(PYTHONPATH=None)) == {"pkg", "single", "sitecustomize", "json", "ast"}


def test_l29_nothing_of_a_worktree_outside_the_main_checkout_is_imported_either(make, tmp_path):
    project = make({**PROJECT, "src/json.py": MARKED})
    project.install({"_z.pth": "import json\n"})
    project.root = tmp_path / "throwaway"  # where the checks at the start of a run take place
    kit.plain_git(project.main, "worktree", "add", "-q", "--detach", str(project.root))
    assert project.problems() == []


def test_l29_a_finder_that_imports_while_it_looks_gets_nothing_of_the_project(make):
    project = make({**PROJECT, "src/colorsys.py": MARKED, "src/json/__init__.py": MARKED})
    project.install({"_lazy.pth": "import json, _lazy\n", "_lazy.py": (
        "import sys\nclass Lazy:\n    @staticmethod\n    def find_spec(name, path=None, target=None):\n"
        "        if name == 'pkg':\n            import colorsys, json\n            assert colorsys.rgb_to_hsv and json.dumps\n"
        "sys.meta_path.insert(0, Lazy)\n"
    )})
    assert project.problems() == []


def test_l29_the_environments_own_start_files_still_run(make):
    """Also when the environment lies in the main checkout, as ``.venv`` does."""
    project = make()
    project.install({"_own.pth": "import _own\n", "_own.py": f"import sys; sys.path.insert(0, {str(project.main / 'src')!r})\n"})
    assert set(project.found()) == {"pkg", "single"}


def test_l29_the_look_up_runs_in_the_sandbox_of_the_session(make):
    project = make()
    assert project.problems() == []
    [command] = project.runner.commands
    before, after = command[:command.index("--")], kit.confined_command(command)
    assert before[1:6] == ["sandbox", "-C", str(project.root), "-P", ":workspace"]
    names = [value.split(".")[2].split("=")[0] for value in before[7::2]]
    assert set(before[6::2]) == {"-c"} and {"PYTHONPATH", "UV_OFFLINE", "UV_NO_SYNC", "KATA_CHECK_PYTHON"} <= set(names)  # AM-107
    assert after[:5] == [project.env()["KATA_CHECK_PYTHON"], "-E", "-S", "-B", "-c"]
    assert after[6:] == [str(project.main), str(project.root), "pkg", "single"]


def test_l22_without_a_sandbox_nothing_is_looked_up(make):
    project = make()
    (Path(project.run.deps.environ["PATH"]) / ("codex.exe" if os.name == "nt" else "codex")).unlink()
    with pytest.raises(Refusal) as refused:
        project.problems()
    assert refused.value.code == "program-missing" and project.runner.commands == []


# --------------------------------------------------------------------------- #
# Which names count
# --------------------------------------------------------------------------- #


def names(root: Path) -> set[str]:
    return set(krun_packages._project_modules(root)[0])


def test_l29_modules_files_and_packages_of_every_source_folder(tmp_path):
    for name in (
        "pyproject.toml", "setup.py", "src/one.py", "src/pkg/__init__.py", "src/pkg/inner/__init__.py", "src/pkg/part.py",
        "src/space/deep/leaf/__init__.py", "src/space/loose.py", "libs/other/pyproject.toml", "libs/other/tool.py",
    ):
        put(tmp_path / name)
    # "src.one" and "libs.other.tool" are no names, and neither is "leaf": "src/space/deep" is a namespace (AM-49).
    assert names(tmp_path) == {"setup", "one", "pkg", "space.deep.leaf", "space.loose", "tool"}


def test_l29_what_python_cannot_import_by_name_does_not_count(tmp_path):
    for name in (
        "pyproject.toml", "my-script.py", "my-folder/a.py", "__init__.py", "__main__.py", "notes.txt", "data/notes.txt",
        "tests/test_a.py", "docs/conf.py", "examples/demo.py", "__pycache__/a.py", "node_modules/a.py", "env/lib/a.py",
        "env/pyvenv.cfg", ".kata/a.py", ".hidden/a.py", "folder.py/a.txt",
    ):
        put(tmp_path / name)
    assert names(tmp_path) == set()
    put(tmp_path / "tests" / "__init__.py")  # now it is a package
    put(tmp_path / "space" / "tests" / "a.py")  # not at the top of a source folder
    assert names(tmp_path) == {"tests", "space.tests.a"}


def test_l29_a_source_folder_that_is_a_package_too_counts(tmp_path):
    for name in ("pyproject.toml", "tool/pyproject.toml", "tool/__init__.py", "tool/part.py"):
        put(tmp_path / name)
    assert names(tmp_path) == {"tool", "part"}


def test_l29_packages_beside_no_pyproject_count(tmp_path):
    for name in ("setup.py", "pkg/__init__.py", "scripts/a.py", "tests/__init__.py", "my-pkg/__init__.py", "src/one.py"):
        put(tmp_path / name)
    modules, unlisted = krun_packages._project_modules(tmp_path)
    assert (set(modules), unlisted) == ({"pkg", "one"}, {"pkg"})
    put(tmp_path / "src" / "pkg" / "__init__.py")
    modules, unlisted = krun_packages._project_modules(tmp_path)
    assert (modules["pkg"], unlisted) == (str(tmp_path / "src" / "pkg" / "__init__.py"), set())


def test_l29_a_module_in_two_source_folders_has_the_file_of_the_first(tmp_path):
    for name in ("src/one.py", "pyproject.toml", "one.py"):
        put(tmp_path / name)
    assert krun_packages._project_modules(tmp_path)[0] == {"one": str(tmp_path / "src" / "one.py")}


@posix_only
def test_l29_a_link_into_the_main_checkout_is_reported(make):
    project = make()
    shutil.rmtree(project.root / "src" / "pkg")
    (project.root / "src" / "pkg").symlink_to(project.main / "src" / "pkg")
    (project.root / "src" / "single.py").unlink()
    (project.root / "src" / "single.py").symlink_to(project.main / "src" / "single.py")
    (project.root / "src" / "around").symlink_to(project.root / "src")  # no package: not entered
    assert set(project.found()) == {"pkg", "single"}


# --------------------------------------------------------------------------- #
# Folders without __init__.py
# --------------------------------------------------------------------------- #

SPACE = {"pyproject.toml": "", "src/space/deep/pkg/__init__.py": MARKED, "src/space/loose.py": MARKED}


def test_l29_a_namespace_shared_with_an_installed_package_is_no_problem(make):
    project = make(SPACE)
    project.editable()
    project.install({"space/deep/theirs/__init__.py": ""})
    assert project.problems() == []
    assert project.found(PYTHONPATH=None) == {
        "space.deep.pkg": ("origin-outside", str(project.main / "src/space/deep/pkg/__init__.py")),
        "space.loose": ("origin-outside", str(project.main / "src/space/loose.py")),
    }


def test_l29_each_module_of_a_namespace_is_judged_on_its_own(make):
    project = make(SPACE)
    put(project.main / "early" / "space" / "loose.py")
    path = os.pathsep.join([str(project.main / "early"), project.env()["PYTHONPATH"]])
    assert project.found(PYTHONPATH=path) == {"space.loose": ("origin-outside", str(project.main / "early/space/loose.py"))}


def test_l29_a_namespace_that_a_pth_file_fixed_to_the_main_checkout(make):
    """What older setuptools versions write: the namespace exists before any import, with one folder only."""
    project = make({"pyproject.toml": "", "src/space/loose.py": MARKED, "src/space/pkg/__init__.py": MARKED})
    folder = str(project.main / "src" / "space")
    project.install({"_sample-nspkg.pth": (
        f"import sys, types; m = sys.modules.setdefault('space', types.ModuleType('space')); m.__path__ = [{folder!r}]\n"
    )})
    assert project.found() == {
        "space.loose": ("origin-outside", str(project.main / "src/space/loose.py")),
        "space.pkg": ("origin-outside", str(project.main / "src/space/pkg/__init__.py")),
    }


def test_l29_a_package_that_became_a_plain_folder_elsewhere(make):
    """The module is only a folder without __init__.py there. Its place is still named."""
    project = make()
    project.install({"pkg/part.py": ""})
    assert project.found(PYTHONPATH=None)["pkg"] == ("origin-outside", str(project.site / "pkg"))


def test_l29_a_plain_folder_with_the_name_of_an_installed_package(make):
    project = make({"pyproject.toml": "", "alembic/env.py": MARKED, "alembic/versions/a.py": MARKED})
    project.install({"alembic/__init__.py": ""})
    assert project.problems() == []
    project.install({"alembic/env.py": ""})  # now this name does lead to another file
    assert project.found() == {"alembic.env": ("origin-outside", str(project.site / "alembic" / "env.py"))}


def test_l29_a_plain_folder_with_the_name_of_an_installed_file(make):
    project = make({"pyproject.toml": "", "tool/helper.py": MARKED})
    project.install({"tool.py": "", "helper.py": ""})  # "helper" alone is not "tool.helper"
    assert project.problems() == []


# --------------------------------------------------------------------------- #
# Python's own names, and names found nowhere
# --------------------------------------------------------------------------- #


def test_l29_a_module_that_shadows_a_standard_one(make):
    project = make({"pyproject.toml": "", "src/colorsys.py": MARKED, "src/json/__init__.py": MARKED})
    assert project.problems() == []
    found = project.found(PYTHONPATH=None)
    assert set(found) == {"colorsys", "json"}
    assert Path(found["colorsys"][1]).name == "colorsys.py" and not krun_env.lies_in(found["colorsys"][1], [project.main])


def test_l29_a_module_with_a_built_in_name_is_no_problem(make):
    """Python loads its own ``sys`` in every checkout, so no wrong copy of the project's file is ever tested."""
    project = make({"pyproject.toml": "", "src/sys.py": MARKED, "src/fine.py": MARKED})
    assert project.found() == {}
    assert project.found(PYTHONPATH=None) == {"fine": ("module-not-found", str(project.root / "src" / "fine.py"))}


def test_l29_a_module_found_nowhere_is_named_with_its_file(make):
    project = make({"pyproject.toml": "", "src/space/loose.py": MARKED, "src/single.py": MARKED})
    src = project.root / "src"
    assert project.found(PYTHONPATH=None) == {
        "single": ("module-not-found", str(src / "single.py")),
        "space.loose": ("module-not-found", str(src / "space/loose.py")),
    }


def test_l29_a_top_package_without_a_pyproject_is_reported_only_when_it_is_loaded_from_elsewhere(make):
    project = make({"setup.py": "", "flat/__init__.py": MARKED})
    python = krun_env.check_env({**project.run.record, "packages": {"python": str(project.environment)}}, project.root, None)
    env = {"KATA_CHECK_PYTHON": python["KATA_CHECK_PYTHON"]}
    assert project.problems(**env) == []
    project.editable(".")
    assert project.found(**env) == {"flat": ("origin-outside", str(project.main / "flat" / "__init__.py"))}


# --------------------------------------------------------------------------- #
# No environment, no modules, no answer
# --------------------------------------------------------------------------- #


def test_l29_without_an_environment_nothing_runs_and_the_modules_are_named(make):
    project = make()
    shutil.rmtree(project.environment)
    missing = project.env()["KATA_CHECK_PYTHON"]
    for changes, place in (({}, missing), ({"KATA_CHECK_PYTHON": None}, "the project names none")):
        [problem] = project.problems(**changes)
        assert (problem.code, problem.items) == ("no-environment", ("pkg", "single"))
        assert place in problem.message and str(project.root / "src" / "pkg" / "__init__.py") in problem.message
    assert project.runner.commands == []


def test_l29_a_project_without_python_modules_has_no_problem(make):
    project = make({"package.json": "{}", "scripts/build.py": "", "index.ts": ""})
    assert project.problems(KATA_CHECK_PYTHON=None) == [] and project.runner.commands == []


GOOD = "kata-origins:[(None, 'x'), (None, 'x')]"


@pytest.mark.parametrize("answer", [
    Completed((), 1, GOOD, "Traceback"), Completed((), 124, GOOD, "", True), Completed((), 0, GOOD, "", True),
    Completed((), 0, "", ""), Completed((), 0, "kata-origins:[(None", ""), Completed((), 0, "kata-origins:f()", ""),
    Completed((), 0, "kata-origins:{1: 2, 3: 4}", ""), Completed((), 0, "kata-origins:[(None, 'x')]", ""),
    Completed((), 0, "kata-origins:[(None, 'x'), (None,)]", ""), Completed((), 0, "kata-origins:[(None, 'x'), (None, 1)]", ""),
    Completed((), 0, "kata-origins:[(None, 'x'), 'ab']", ""), Completed((), 0, f"text {GOOD}", ""),
])
def test_l29_an_unusable_answer_is_a_problem_and_never_a_pass(make, answer):
    project = make()
    project.runner.answer = answer
    [problem] = project.problems()
    assert (problem.code, problem.items) == ("origins-unknown", ("pkg", "single"))
    assert ("out of time" if answer.timed_out else f"exit code {answer.exit}") in problem.message


def test_l29_other_output_of_the_environment_does_not_matter(make):
    project = make()
    project.install({"_noise.pth": "import sys; sys.stdout.write('hello')\n"})
    assert project.problems() == []
    project.runner.answer = Completed((), 0, f"hello\nkata-origins:early\n{GOOD}\nbye\n", "")
    assert project.problems() == []


def test_l29_many_modules_are_asked_in_several_calls(make, monkeypatch):
    monkeypatch.setattr(krun_packages, "NAMES_PER_CALL", 12)
    project = make({"pyproject.toml": "", **{f"src/{name}.py": MARKED for name in ("a" * 20, "bbbbb", "cccccc", "ddddd")}})
    project.editable()
    assert set(project.found(PYTHONPATH=None)) == {"a" * 20, "bbbbb", "cccccc", "ddddd"}
    asked = [kit.confined_command(command)[8:] for command in project.runner.commands]
    assert asked == [["a" * 20], ["bbbbb", "cccccc"], ["ddddd"]]


def test_am_107_a_group_too_long_for_windows_is_asked_in_halves(make, monkeypatch):
    project = make({"pyproject.toml": "", **{f"src/{name}.py": MARKED for name in ("aa", "bb", "cc")}})
    project.editable()
    confined, asked = krun_packages.confined, []

    def short(run, root, argv, *rest, **options):
        names = argv[argv.index(os.fspath(root)) + 1:]
        if len(names) > 1:
            raise krun_env.Refusal("command-too-long", "too long")
        asked.extend(names)
        return confined(run, root, argv, *rest, **options)
    monkeypatch.setattr(krun_packages, "confined", short)
    assert project.problems() == [] and asked == ["aa", "bb", "cc"]
    monkeypatch.setattr(krun_packages, "confined", lambda *_given, **_options: (_ for _ in ()).throw(krun_env.Refusal("command-too-long", "too long")))
    with pytest.raises(krun_env.Refusal):  # one name alone does not fit either
        project.problems()


# --------------------------------------------------------------------------- #
# The real program. No model, no account, a temporary CODEX_HOME
# --------------------------------------------------------------------------- #


@pytest.mark.codex_local
@posix_only
def test_p68_real_an_editable_install_in_the_real_sandbox(tmp_path):
    if shutil.which("codex") is None:
        pytest.skip("codex program not found")
    ground = Path(os.environ.get("KATA_CODEX_LOCAL_DIR") or Path(__file__).resolve().parents[2] / ".kata").resolve()
    if krun_env.lies_in(ground, krun_env.DEFAULT_DEPS.temp_dirs):
        pytest.skip("this checkout lies in a temporary folder; KATA_CODEX_LOCAL_DIR names another place")
    ground.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="codex-local-", dir=ground))
    home = tmp_path / "codex-home"
    home.mkdir()
    try:
        project = Project(base, PROJECT, krun_env.Deps(environ={**krun_env.operator_environ(), "CODEX_HOME": str(home)}))
        project.editable()
        escaped = project.main / "written"
        project.install({"_try.pth": f"import os; open({str(escaped)!r}, 'w')\n"})
        assert project.problems() == []
        assert project.found(PYTHONPATH=None) == {
            "pkg": ("origin-outside", str(project.main / "src" / "pkg" / "__init__.py")),
            "single": ("origin-outside", str(project.main / "src" / "single.py")),
        }
        assert not escaped.exists()  # what the environment starts with ran in the sandbox too
    finally:
        shutil.rmtree(base)  # ``ground`` stays: another test may be using it


# --------------------------------------------------------------------------- #
# Installing (L28, L29). One repository for all tests; each starts with clean worktrees and a clean record
# --------------------------------------------------------------------------- #

NPM = "https://registry.npmjs.org/"
HASH = "sha512-" + "A" * 86 + "=="
SHA = "--hash=sha256:" + "0" * 64
LISTING = f'''; "default" config from default values

allow-git = "all"
; registry = "http://overridden.example/" ; overridden by user
registry = "{NPM}"

; "user" config
@acme:registry = "https://npm.acme.example/"
//npm.acme.example/:_authToken = (protected)
'''


def archive(name: str, base: str = NPM) -> dict:
    return {"version": "1.0.0", "resolved": f"{base}{name}/-/{name.rpartition('/')[2]}-1.0.0.tgz", "integrity": HASH}


def package_lock(package: dict, **entries: dict) -> str:
    return json.dumps({"lockfileVersion": 3, "packages": {"": package, **entries}})


#: An npm project with one workspace package and one dependency.
ROOT = {"name": "sample", "workspaces": ["packages/*"], "dependencies": {"left": "^1.0.0"}}
NODE = {
    "package.json": json.dumps(ROOT),
    "packages/core/package.json": '{"name": "core"}',
    "package-lock.json": package_lock(ROOT, **{
        "node_modules/left": archive("left"), "node_modules/core": {"resolved": "packages/core", "link": True}, "packages/core": {"version": "1.0.0"},
    }),
}
UV_LOCK = '''version = 1
[[package]]
name = "a"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
wheels = [{ url = "https://files.pythonhosted.org/a.whl", hash = "sha256:00" }]
[[package]]
name = "b"
version = "1.0"
source = { registry = "https://index.example/simple" }
'''
PYTHON = {"pyproject.toml": "[project]\nname = 'sample'\nversion = '1'\n", "uv.lock": UV_LOCK}
STARTED = {"package.json": '{"name": "sample"}', "package-lock.json": package_lock({"name": "sample"}), **PYTHON}


class Managers:
    """Stands in for npm and uv: records each call and leaves in its folder what the real program would."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], Path, dict[str, str]]] = []
        self.listing = LISTING
        self.installs = {"left": {}}  # package -> its package.json
        self.exported = f"a==1.0 \\\n    {SHA}\n"
        self.fails: dict[str, Completed] = {}  # first arguments -> answer

    def __call__(self, argv, *, cwd, env, timeout, stdin=None) -> Completed:
        assert timeout > 0
        program, *arguments = argv
        name = Path(program).name.partition(".")[0]
        self.calls.append(([name, *arguments], Path(cwd), dict(env)))
        out = ""
        if arguments[0] == "config":
            out = self.listing
        elif arguments[0] == "ci":
            for package, content in self.installs.items():
                put(Path(cwd, "node_modules", package, "package.json"), json.dumps({"name": package, **content}))
            put(Path(cwd, "node_modules", ".package-lock.json"), "{}")
            for folder in Path(cwd, "packages").glob("*"):
                Path(cwd, "node_modules", folder.name).symlink_to(folder)
        elif arguments[0] == "export":
            out = self.exported
        elif arguments[0] == "venv":
            put(Path(cwd, arguments[-1], *(("Scripts", "python.exe") if os.name == "nt" else ("bin", "python"))))
        return self.fails.get(arguments[0], Completed(tuple(argv), 0, out, ""))

    def commands(self) -> list[list[str]]:
        return [command for command, _, _ in self.calls]

    def installed(self) -> list[list[str]]:
        """Every call but npm's look at its settings."""
        return [command for command in self.commands() if command[1] != "config"]


class Bench:
    """A run with the tasks T1, which wants packages, and T2, which is running. Both have worktrees."""

    def __init__(self, base: Path) -> None:
        made = krun_runkit.make_run(base, files=STARTED, worktree=True)
        self.main, self.run = made.repo, made.run
        self.integration = Path(self.run.record["integration"]["path"])
        self.trees = {}
        for task in ("T1", "T2"):
            attempt = krun_runkit.attempt(self.run, task)
            kit.plain_git(self.main, "worktree", "add", "-q", "-b", attempt["branch"], attempt["path"], made.commit)
            krun_record.move(self.run, task, "running", attempt=attempt)
            self.trees[task] = Path(attempt["path"])
        krun_record.move(self.run, "T1", "unverified")
        self.tree = self.trees["T1"]
        self.run.save()
        self.record = copy.deepcopy(self.run.record)

    def start(self, tmp_path: Path) -> None:
        for root in (self.integration, *self.trees.values()):
            kit.plain_git(root, "clean", "-q", "-ffdx")
            kit.plain_git(root, "checkout", "-q", "--", ".")
        for left in (".venv", "node_modules", "install"):
            shutil.rmtree(self.main / left, ignore_errors=True)
        self.managers = Managers()
        programs = tmp_path / "bin"
        for name in ("npm", "uv"):
            put(programs / (name + (".exe" if os.name == "nt" else "")), "never started").chmod(0o755)
        self.python = put(tmp_path / "python" / "python3.13", "never started")
        self.environ = {"PATH": str(programs)}
        self.install_root = tmp_path / "install"
        self.run.record = copy.deepcopy(self.record)
        self.run.record["basePythons"] = {".": str(self.python)}
        self.run.deps = kit.make_deps(run=self.managers, environ=self.environ, home=tmp_path / "home", install_root=self.install_root)
        self.folder = krun_env.outside_folder(self.main, krun_runkit.RUN_ID, "packages", self.run.deps)

    def write(self, files: dict[str, str | None], root: Path | None = None) -> None:
        for name, text in files.items():
            if text is None:
                (root or self.tree).joinpath(name).unlink()
            else:
                put((root or self.tree) / name, text)

    def call(self, approved: str | None = None) -> krun_env.OpResult:
        return op_install_packages(self.run, Namespace(task="T1", approved=approved))

    def question(self, approved: str | None = None) -> Question:
        with pytest.raises(Question) as caught:
            self.call(approved)
        return caught.value

    def refusal(self, approved: str | None = None) -> Refusal:
        with pytest.raises(Refusal) as caught:
            self.call(approved)
        return caught.value

    def install(self) -> krun_env.OpResult:
        assert self.question().code == "install-packages"
        return self.call("yes")

    def items(self) -> list[tuple[str, str]]:
        """The state and folder number of every package item."""
        return [(item["state"], Path(item["name"]).name) for item in self.run.record["items"] if item["type"] == "packages"]

    def links(self, root: Path) -> dict[str, str]:
        """What really lies in ``node_modules``."""
        found = {}
        for folder, names, files in os.walk(root / "node_modules"):
            for name in (*names, *files):
                path = Path(folder, name)
                if path.is_symlink():
                    found[path.relative_to(root).as_posix()] = os.readlink(path)
        return found


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    return Bench(tmp_path_factory.mktemp("installs"))


@pytest.fixture
def bench(shared, tmp_path):
    shared.start(Path(os.path.realpath(tmp_path)))
    return shared


# ----- npm


@posix_only
def test_l28_npm_gets_exactly_its_command_in_the_runs_folder(bench):
    bench.write(NODE)
    asked = bench.question()
    look = ["npm", "config", "ls", "-l", "--no-update-notifier"]
    assert bench.managers.commands() == [look]
    done = bench.call("yes, go on")
    assert bench.managers.installed() == [["npm", "ci", "--ignore-scripts", "--allow-git=none"]]
    new = bench.folder / "1"
    assert {cwd for _, cwd, _ in bench.managers.calls} == {new}
    assert (done.exit, done.data["set"], done.data["python"]) == (0, str(new), None)
    assert done.data["files"] == sorted(NODE) and done.data["commit"] is None
    assert all((new / name).read_text(encoding="utf-8") == text for name, text in NODE.items())
    assert bench.run.record["packages"]["set"] == str(new) and bench.items() == [("created", "1")]
    assert krun_env.check_env(bench.run.record, bench.tree, None)["KATA_PACKAGE_SOURCE"] == str(new)
    assert str(new) in asked.text


@posix_only
def test_am_53_the_tasks_and_the_integration_worktree_lead_to_the_new_set_and_another_to_its_old_one(bench):
    record = bench.run.record["packages"]
    put(bench.main / "node_modules" / "old" / "package.json", "{}")
    places = (bench.tree, bench.integration, bench.trees["T2"])
    for root in places:
        record["links"][str(root)] = package_links.link_tree(bench.main, root)
    old = bench.links(bench.trees["T2"])
    assert old == {"node_modules/old": str(bench.main / "node_modules" / "old")}
    bench.write(NODE)
    done = bench.install()
    new = bench.folder / "1" / "node_modules" / "left"
    assert bench.links(bench.tree) == {"node_modules/left": str(new), "node_modules/core": str(bench.tree / "packages" / "core")}
    assert bench.links(bench.integration) == {"node_modules/left": str(new)}  # it does not have the new package of the project yet
    assert bench.links(bench.trees["T2"]) == old
    assert all(record["links"][str(root)] == bench.links(root) for root in places)
    assert done.data["links"] == {str(bench.tree): 2, str(bench.integration): 1}
    assert (bench.main / "node_modules" / "old" / "package.json").is_file()


@pytest.mark.parametrize("approved", [None, "yes"])
def test_am_53_refused_while_the_task_runs(bench, approved):
    bench.write(NODE)
    bench.run.record["tasks"]["T1"]["state"] = "running"
    refusal = bench.refusal(approved)
    assert (refusal.code, refusal.items, refusal.exit) == ("task-running", ("T1",), 2)
    assert not bench.managers.calls and not bench.install_root.exists()


@pytest.mark.parametrize(("state", "code"), [("open", "fingerprint-open"), ("matched", None)])
def test_l18_refused_while_a_fingerprint_is_open_because_new_links_would_void_its_result(bench, state, code):
    bench.write(NODE)
    krun_env.write_in(bench.run.dir, "fingerprints/3.json", json.dumps({"id": 3, "role": "evaluator", "state": state}).encode())
    if code is None:
        assert bench.question().exit == 3
    else:
        refusal = bench.refusal(None)
        assert (refusal.code, refusal.items) == (code, ("3",)) and not bench.managers.calls


def test_l28_refused_for_a_task_that_never_started_or_waits_for_an_answer(bench):
    with pytest.raises(Refusal, check=lambda refusal: refusal.code == "not-started"):
        op_install_packages(bench.run, Namespace(task="T9", approved=None))
    krun_record.ask(bench.run, "task", "Which one?", task="T1")
    assert bench.refusal("yes").code == "task-parked"


@posix_only
def test_l28_without_an_approval_nothing_is_installed(bench):
    bench.write({**NODE, **PYTHON, "uv.lock": UV_LOCK + "\n"})
    before = copy.deepcopy(bench.run.record["packages"])
    for _ in range(2):
        assert bench.question().exit == 3
        assert bench.managers.installed() == []
    assert bench.run.record["packages"] == before
    assert not list(bench.install_root.rglob("node_modules")) and not list(bench.install_root.rglob("venv"))
    assert bench.items() == [("created", "1"), ("created", "2")]  # the second call found both folders
    assert bench.refusal("  ").code == "no-answer"


@posix_only
def test_l28_an_install_never_makes_packages_inside_the_project(bench):
    bench.write({**NODE, "uv.lock": UV_LOCK + "\n"})
    before = {path for path in bench.main.rglob("*") if ".git" not in path.parts}
    bench.install()
    made = {path for path in bench.main.rglob("*") if ".git" not in path.parts} - before
    assert made and all(path.is_symlink() or path.name == "node_modules" for path in made)
    assert all(bench.folder in cwd.parents for _, cwd, _ in bench.managers.calls)


@posix_only
def test_l28_an_approval_holds_only_for_what_was_shown(bench):
    bench.write(NODE)
    assert bench.question("yes").code == "install-packages"  # nothing was shown before
    bench.write({"packages/core/package.json": '{"name": "core", "version": "2.0.0"}'})
    assert bench.question("yes").code == "install-packages"
    bench.managers.listing = LISTING.replace("npm.acme.example", "npm.other.example")
    assert "npm.other.example" in bench.question("yes").items
    assert bench.managers.installed() == [] and bench.items() == [("removed", "1"), ("removed", "2"), ("created", "3")]
    assert os.listdir(bench.folder) == ["3"]
    assert bench.call("yes").data["set"] == str(bench.folder / "3")


@posix_only
def test_r_b2_the_question_names_folder_command_and_every_host(bench):
    lock = json.loads(NODE["package-lock.json"])
    lock["packages"]["node_modules/@acme/x"] = archive("@acme/x", "https://npm.acme.example/")
    lock["packages"]["node_modules/y"] = archive("y", "https://npm.project.example/")
    bench.write({**NODE, "package-lock.json": json.dumps(lock), ".npmrc": "@project:registry=https://npm.project.example/\n"})
    asked = bench.question()
    hosts = ("npm.acme.example", "npm.project.example", "registry.npmjs.org")
    assert asked.items == hosts and asked.options == ("approve", "stop")
    for text in (*hosts, str(bench.folder / "1"), "npm ci --ignore-scripts --allow-git=none", ".npmrc, package-lock.json", "differ"):
        assert text in asked.text
    assert "overridden.example" not in asked.text


def test_r_b2_an_npm_without_allow_git_is_refused(bench):
    bench.write(NODE)
    bench.managers.listing = LISTING.replace("allow-git", "allow-other")
    for approved in (None, "yes"):
        assert bench.refusal(approved).code == "npm-too-old"
    assert bench.managers.installed() == [] and {state for state, _ in bench.items()} == {"removed"}
    bench.managers.listing = LISTING.replace("allow-git =", "; allow-git =")
    assert bench.question().code == "install-packages"


@pytest.mark.parametrize(("listing", "code"), [
    (LISTING.replace("https://npm.acme.example/", "http://npm.acme.example/"), "registry-refused"),
    (LISTING.replace(f'\nregistry = "{NPM}"', '\nregistry = "https://me:secret@npm.acme.example/"'), "registry-refused"),
])
def test_l28_a_registry_that_npm_reports_must_be_https(bench, listing, code):
    bench.write(NODE)
    bench.managers.listing = listing
    refusal = bench.refusal()
    assert (refusal.code, refusal.items) == (code, ("npm.acme.example",)) and "secret" not in refusal.message


def test_l28_an_npm_that_does_not_answer_is_refused(bench):
    bench.write(NODE)
    bench.managers.fails["config"] = Completed(("npm",), 1, LISTING, "")
    assert bench.refusal().code == "npm-unusable"


def test_l28_an_archive_from_a_registry_that_only_the_lockfile_knows_is_refused_before_the_install(bench):
    bench.write({**NODE, "package-lock.json": NODE["package-lock.json"].replace(NPM, "https://npm.stranger.example/")})
    refusal = bench.refusal("yes")
    assert refusal.code == "packages-refused" and "not below a registry in use" in refusal.items[0]
    assert bench.managers.installed() == [] and bench.items() == [("removed", "1")]


@pytest.mark.parametrize(("name", "text", "why"), [
    ("package-lock.json", NODE["package-lock.json"].replace(f"{NPM}left/-/left-1.0.0.tgz", "git+ssh://git@github.com/a/left.git"), "node_modules/left"),
    ("package-lock.json", NODE["package-lock.json"].replace(HASH, ""), "node_modules/left"),
    ("package-lock.json", NODE["package-lock.json"].replace('"resolved": "packages/core"', '"resolved": "../core"'), "node_modules/core"),
    ("package-lock.json", NODE["package-lock.json"].replace(": 3", ": 1"), "version 1"),
    ("npm-shrinkwrap.json", "{", "not valid JSON"),
    ("package.json", json.dumps({**ROOT, "workspaces": ["packages/*", "../x"]}), "workspace ../x"),
    ("package.json", json.dumps({**ROOT, "dependencies": {"left": "github:a/left"}}), "dependencies left"),
    ("packages/core/package.json", '{"dependencies": {"b": "file:../../../b"}}', "dependencies b"),
    (".npmrc", "git=./evil\n", "git"), (".npmrc", "script-shell=./evil\n", "script-shell"),
    (".npmrc", "registry=http://registry.example/\n", "registry"), (".npmrc", "save-prefix=${TOKEN}\n", "save-prefix"),
])
def test_l28_a_refused_file_is_named_before_npm_starts(bench, name, text, why):
    bench.write({**NODE, name: text})
    for approved in (None, "yes"):
        refusal = bench.refusal(approved)
        assert refusal.code == "packages-refused" and len(refusal.items) == 1
        assert refusal.items[0].startswith(f"{name}: ") and why in refusal.items[0] and refusal.items[0] in refusal.message
    assert bench.managers.calls == [] and not bench.install_root.exists()


def test_l28_a_file_that_is_no_text_or_a_link_is_refused(bench):
    bench.write(NODE)
    (bench.tree / ".npmrc").write_bytes(b"\xff")
    assert (bench.refusal().code, bench.refusal().items) == ("packages-refused", (".npmrc",))
    if os.name != "nt":
        (bench.tree / ".npmrc").unlink()
        (bench.tree / ".npmrc").symlink_to(put(bench.install_root.parent / "elsewhere"))
        assert bench.refusal().code == "link-in-path"
    assert bench.managers.calls == []


def test_l28_npm_needs_a_lockfile(bench):
    bench.write({"package.json": NODE["package.json"], "package-lock.json": None})
    assert (bench.refusal().code, bench.refusal().items) == ("no-lockfile", ("package.json",))
    assert bench.managers.calls == []


@posix_only
def test_l28_the_managers_environment_holds_only_what_is_listed(bench):
    kept = {"LANG": "C", "LC_ALL": "C", "TMPDIR": "/tmp/x", "HTTPS_PROXY": "http://proxy.example", "no_proxy": "localhost"}
    dropped = ("npm_config_registry", "NPM_TOKEN", "NODE_OPTIONS", "UV_INDEX", "UV_PYTHON", "PIP_INDEX_URL", "GITHUB_TOKEN", "HOME", "NODE_AUTH_TOKEN",
               "VIRTUAL_ENV", "PYTHONPATH", "GIT_DIR", "LANGFLOW_KEY", "SYSTEMROOT")
    bench.environ.update(kept, **dict.fromkeys(dropped, "secret"))
    bench.environ["PATH"] = os.pathsep.join([bench.environ["PATH"], "relative", str(bench.tree)])
    bench.write({**NODE, "uv.lock": UV_LOCK + "\n"})
    bench.install()
    wanted = {**kept, "PATH": bench.environ["PATH"].split(os.pathsep)[0], "HOME": str(bench.run.deps.home)}
    assert {command[0] for command in bench.managers.commands()} == {"npm", "uv"}
    assert all(env == wanted for _, _, env in bench.managers.calls)


def test_l28_the_home_folder_has_its_own_name_on_windows(bench):
    bench.run.deps = kit.make_deps(environ={**bench.environ, "SYSTEMROOT": "C:/Windows", "Temp": "C:/t"}, os_name="nt", home=Path("/h"))
    env = krun_packages._manager_env(bench.run)
    assert env == {"PATH": bench.environ["PATH"], "USERPROFILE": str(Path("/h")), "SYSTEMROOT": "C:/Windows", "Temp": "C:/t"}


@pytest.mark.parametrize("name", ["npm", "uv"])
def test_l31_a_program_inside_the_project_is_never_started(bench, name):
    fake = put(bench.tree / "bin" / name, "planted")
    fake.chmod(0o755)
    program = Path(bench.environ["PATH"]) / name
    program.unlink(missing_ok=True)
    bench.write(NODE if name == "npm" else {"uv.lock": UV_LOCK + "\n"})
    if os.name != "nt":
        program.symlink_to(fake)
        assert bench.refusal("yes").code == "program-in-project"
        program.unlink()
    bench.environ["PATH"] = os.pathsep.join([bench.environ["PATH"], str(fake.parent)])
    if os.name != "nt":
        assert bench.refusal("yes").code == "program-missing"
    assert bench.managers.calls == []


@posix_only
@pytest.mark.parametrize("answer", [Completed(("npm", "ci"), 1, "", "npm error one\n"), Completed(("npm", "ci"), 124, "slow", "", True)])
def test_l28_a_failed_install_leaves_no_folder_and_no_change(bench, answer):
    bench.write(NODE)
    bench.managers.fails["ci"] = answer
    before = copy.deepcopy(bench.run.record["packages"])
    done = bench.install()
    assert (done.exit, done.data["failed"], done.data["output"]) == (1, ["npm", "ci"], answer.err.strip() or answer.out)
    assert ("took too long" if answer.timed_out else "exit code 1") in done.notes[0]
    assert bench.run.record["packages"] == before and bench.links(bench.tree) == {}
    assert os.listdir(bench.folder) == [] and bench.items() == [("removed", "1")]
    assert bench.question("yes").code == "install-packages"  # another try needs another approval


@posix_only
def test_l28_a_package_with_an_install_script_is_asked_about_before_it_is_used(bench):
    bench.managers.installs = {
        "left": {"scripts": {"postinstall": "x"}}, "@acme/deep": {}, "@acme/deep/node_modules/inner": {"scripts": {"install": "x"}},
        "fine": {"scripts": {"test": "x", "install": ""}}, "odd": {"scripts": ["install"]},
    }
    bench.write(NODE)
    assert bench.question().code == "install-packages"
    asked = bench.question("yes")
    assert (asked.code, asked.items) == ("package-scripts", ("inner", "left"))
    assert all(text in asked.text for text in ("inner, left", str(bench.folder / "1"), "never runs"))
    assert bench.run.record["packages"]["set"] is None and bench.links(bench.tree) == {}
    assert bench.question().code == "package-scripts"
    done = bench.call("use them")
    assert done.data["set"] == str(bench.folder / "1") and bench.links(bench.tree)
    assert len(bench.managers.installed()) == 1


@posix_only
def test_l28_an_answer_to_a_new_install_question_does_not_answer_the_one_about_scripts(bench):
    bench.managers.installs = {"left": {"scripts": {"install": "x"}}}
    bench.write({**NODE, "uv.lock": UV_LOCK + "\n"})
    bench.question()
    assert bench.question("yes").code == "package-scripts"
    bench.write({"uv.lock": UV_LOCK + "\n\n"})
    assert bench.question("use them").code == "install-packages"
    assert bench.question("yes").code == "package-scripts"
    assert bench.run.record["packages"]["set"] is None and bench.links(bench.tree) == {}
    assert bench.call("use them").exit == 0


@posix_only
def test_l28_a_package_that_builds_itself_counts_as_one_with_a_script(tmp_path):
    put(tmp_path / "node_modules" / "native" / "binding.gyp", "{}")
    put(tmp_path / "node_modules" / ".cache" / "binding.gyp", "{}")
    (tmp_path / "node_modules" / "own").symlink_to(tmp_path / "node_modules" / "native")
    found = list(krun_packages._installed(tmp_path / "node_modules"))
    assert [name for name, place in found if krun_packages._has_install_script(place)] == ["native"]


@posix_only
def test_l28_unattended_each_question_parks_the_task(bench):
    bench.run.record["attended"] = False
    bench.managers.installs = {"left": {"scripts": {"install": "x"}}}
    bench.write(NODE)
    for number, (approved, code) in enumerate([(None, "install-packages"), ("yes", "package-scripts")], start=1):
        asked = bench.question(approved)
        assert asked.code == code
        saved = json.loads((bench.run.dir / "record.json").read_text(encoding="utf-8"))
        [question] = [each for each in saved["questions"] if each["answer"] is None]
        assert (question["id"], question["scope"], question["task"], question["text"]) == (number, "task", "T1", asked.text)
        assert (saved["tasks"]["T1"]["state"], saved["tasks"]["T1"]["parkedFrom"]) == ("parked", "unverified")
        assert bench.refusal("yes").code == "task-parked"
        krun_record.op_answer(bench.run, Namespace(id=number, answer="yes"))
    assert bench.call("yes").exit == 0


@posix_only
def test_l28_only_the_files_of_the_project_and_its_own_packages_are_copied(bench):
    bench.write({**NODE, "tests/sample/package.json": '{"dependencies": {"b": "a/b"}}', "packages/core/.npmrc": "git=./evil",
                 "node_modules/x/package.json": "{", "src/index.js": "x"})
    assert bench.install().data["files"] == sorted(NODE)
    copied = {path.relative_to(bench.folder / "1").as_posix() for path in (bench.folder / "1").rglob("*") if path.is_file()}
    assert {name for name in copied if "node_modules" not in name} == set(NODE)


@posix_only
def test_l28_a_set_holds_every_project_that_is_installed_or_changed(bench):
    web = {f"web/{name}": text for name, text in STARTED.items() if name.startswith("package")}
    docs = {name.replace("web", "docs"): text for name, text in web.items()}
    bench.write({**NODE, **web, **docs, "package.json": json.dumps({**ROOT, "workspaces": ["packages/*", "docs"]})})
    bench.write({"package-lock.json": NODE["package-lock.json"].replace('"packages/core": {"version"', '"docs": {}, "packages/core": {"version"')})
    done = bench.install()
    assert [cwd.relative_to(bench.folder / "1").as_posix() for command, cwd, _ in bench.managers.calls if command[1] == "ci"] == [".", "web"]
    assert "docs/package.json" in done.data["files"]  # a member, whose own lockfile npm does not use
    assert "docs/package-lock.json" not in done.data["files"]


def test_l28_which_projects_are_chosen(bench, tmp_path):
    names = ["a/package.json", "a/yarn.lock", "b/package.json", "c/package.json", "py/pyproject.toml"]
    data = {name: b"{}" for name in names}

    def roots(*changed: str) -> list[list[str]]:
        return [part.roots for part in krun_packages._parts(bench.run, "T1", krun_packages._Files(data, [], set(changed), set()))]

    assert roots() == [["a", "b", "c"], ["py"]]
    assert roots("b/package.json") == [["b"]] and roots("py/pyproject.toml") == [["py"]] and roots("a/yarn.lock") == [["a"]]
    bench.run.record["packages"]["set"] = str(tmp_path)
    (tmp_path / "c" / "node_modules").mkdir(parents=True)
    assert roots("b/package.json") == [["b", "c"]] and roots() == [["c"], ["py"]]


@pytest.mark.parametrize(("pattern", "found"), [
    ("packages/*", ["packages/a", "packages/b"]), ("./packages/a/", ["packages/a"]), ("packages/**", ["packages/a", "packages/a/x", "packages/b"]),
    ("**", ["packages/a", "packages/a/x", "packages/b", "web"]), ("{web,packages/{a,b}}", ["packages/a", "packages/b", "web"]), ("we?", ["web"]),
    ("../*", []), ("*", ["web"]),
])
def test_l28_workspace_patterns(pattern, found):
    folders = ["packages/a", "packages/a/x", "packages/b", "web"]
    data = {f"{folder}/package.json": b"{}" for folder in folders}
    for own in ({"package.json": json.dumps({"workspaces": [pattern]}).encode()},
                {"package.json": b"{}", "pnpm-workspace.yaml": json.dumps({"packages": [pattern]}).encode()}):
        assert sorted(krun_packages._workspace(krun_packages._Files(data | own, [], set(), set()), ".")) == found
    without = {"package.json": json.dumps({"workspaces": [pattern, "!packages/a"]}).encode()}
    assert "packages/a" not in krun_packages._workspace(krun_packages._Files(data | without, [], set(), set()), ".")


def test_l28_nothing_to_install(bench):
    bench.write(dict.fromkeys(STARTED))
    assert bench.refusal().code == "nothing-to-install"


# ----- The run's package folder


@pytest.mark.parametrize("where", ["main", "worktree", "common", "temporary"])
def test_b_b3_an_install_root_where_a_worker_can_write_is_refused(bench, where):
    bench.write(NODE)
    root = {"main": bench.main, "worktree": bench.tree, "common": bench.run.common, "temporary": bench.install_root}[where] / "install"
    bench.run.deps = kit.make_deps(run=bench.managers, environ=bench.environ, install_root=root, temp_dirs=(bench.install_root,))
    refusal = bench.refusal("yes")
    assert refusal.code == "install-root-exposed" and "--install-root" in refusal.message
    assert bench.managers.calls == [] and not root.exists()


@posix_only
def test_l28_a_later_install_gets_its_own_folder_and_the_old_one_stays(bench):
    bench.write(NODE)
    bench.install()
    bench.write({"packages/core/package.json": '{"name": "core", "version": "3.0.0"}'})
    assert bench.install().data["set"] == str(bench.folder / "2")
    assert (bench.folder / "1" / "node_modules" / "left").is_dir()  # another worktree may still lead there
    assert bench.links(bench.integration) == {"node_modules/left": str(bench.folder / "2" / "node_modules" / "left")}
    assert bench.items() == [("created", "1"), ("created", "2")]


@posix_only
def test_l28_a_folder_that_cannot_be_made_is_refused(bench):
    bench.write(NODE)
    put(bench.install_root, "a file")
    assert bench.refusal().code == "install-root-unwritable" and bench.items() == [("removed", "1")]


# ----- Links


@posix_only
@pytest.mark.parametrize("where", ["tree", "integration"])
def test_l28_when_the_new_set_cannot_be_linked_the_old_links_are_back(bench, where):
    put(bench.main / "node_modules" / "old" / "package.json", "{}")
    links = bench.run.record["packages"]["links"]
    for root in (bench.tree, bench.integration):
        links[str(root)] = package_links.link_tree(bench.main, root)
    before = copy.deepcopy(bench.run.record["packages"])
    put(getattr(bench, where) / "node_modules" / "left" / "mine.js")
    bench.write(NODE)
    assert bench.question().code == "install-packages"
    refusal = bench.refusal("yes")
    assert (refusal.code, refusal.items) == ("cannot-link", ("node_modules/left",))
    assert bench.run.record["packages"] == before
    assert all(bench.links(root) == before["links"][str(root)] for root in (bench.tree, bench.integration))
    shutil.rmtree(getattr(bench, where) / "node_modules" / "left")
    assert bench.call("yes").exit == 0 and len(bench.managers.installed()) == 1  # installed once


@posix_only
def test_l28_a_link_that_a_worker_changed_is_named_and_nothing_is_replaced(bench, tmp_path):
    put(bench.main / "node_modules" / "old" / "package.json", "{}")
    links = bench.run.record["packages"]["links"]
    links[str(bench.integration)] = package_links.link_tree(bench.main, bench.integration)
    links[str(bench.tree)] = package_links.link_tree(bench.main, bench.tree)
    changed = bench.tree / "node_modules" / "old"
    changed.unlink()
    changed.symlink_to(tmp_path)
    bench.write(NODE)
    bench.question()
    refusal = bench.refusal("yes")
    assert (refusal.code, refusal.items) == ("link-changed", (str(changed),))
    assert bench.links(bench.integration) == links[str(bench.integration)] and os.readlink(changed) == str(tmp_path)


@posix_only
@pytest.mark.parametrize("point", range(4))
def test_l28_a_call_that_was_killed_while_it_linked_can_be_repeated(bench, monkeypatch, point):
    put(bench.main / "node_modules" / "old" / "package.json", "{}")
    for root in (bench.tree, bench.integration):
        bench.run.record["packages"]["links"][str(root)] = package_links.link_tree(bench.main, root)
    bench.write(NODE)
    bench.question()
    bench.run.save()
    count, link = iter(range(9)), package_links.link_tree

    def killed(*arguments):
        step = next(count)
        made = None if step == point / 2 else link(*arguments)
        if step == point // 2:
            raise KeyboardInterrupt  # before or after the links of this worktree were made
        return made

    monkeypatch.setattr(package_links, "link_tree", killed)
    with pytest.raises(KeyboardInterrupt):
        bench.call("yes")
    monkeypatch.undo()
    bench.run.record = json.loads((bench.run.dir / "record.json").read_text(encoding="utf-8"))
    assert bench.call("yes").exit == 0 and len(bench.managers.installed()) == 1
    left = str(bench.folder / "1" / "node_modules" / "left")
    assert bench.links(bench.integration) == {"node_modules/left": left} and bench.links(bench.tree)["node_modules/left"] == left


# ----- Another manager


OTHERS = {"pnpm": ("pnpm-lock.yaml", "pnpm-workspace.yaml"), "yarn": ("yarn.lock", ".yarnrc.yml"), "bun": ("bun.lock", "bunfig.toml")}


@posix_only
@pytest.mark.parametrize("manager", OTHERS)
@pytest.mark.parametrize("named", ["by-lockfile", "by-package-file"])
def test_am_52_another_manager_is_the_operators_to_run(bench, manager, named):
    lock, settings = OTHERS[manager]
    package = ROOT if named == "by-lockfile" else {**ROOT, "packageManager": f"{manager}@1.0.0"}
    files = {"package.json": json.dumps(package), "packages/core/package.json": NODE["packages/core/package.json"], settings: "x: 1\n",
             ".npmrc": "git=./x\n", **({lock: "x\n"} if named == "by-lockfile" else {})}
    bench.write({**files, ".pnpmfile.cjs": "x", ".yarn/releases/yarn.cjs": "x"})
    asked = bench.question()
    folder = bench.folder / "1"
    copied = {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()}
    assert copied == {*files, "package-lock.json"}
    for text in (manager, str(folder), "did not check", ".pnpmfile.cjs, .yarn/releases/yarn.cjs", "differ from the run's starting commit: "):
        assert text in asked.text
    assert all(name in asked.text.rpartition("starting commit: ")[2] for name in files)
    assert "package-lock.json" not in asked.text.rpartition("starting commit: ")[2]  # it is the one of the starting commit

    refusal = bench.refusal("done")
    assert (refusal.code, refusal.items) == ("packages-missing", ("left (package.json)",)) and str(folder) in refusal.message
    put(folder / "node_modules" / "left" / "package.json", "{}")
    done = bench.call("done")
    assert done.data["set"] == str(folder) == bench.run.record["packages"]["set"]
    assert bench.links(bench.tree) == {"node_modules/left": str(folder / "node_modules" / "left")}
    assert bench.managers.calls == []


@posix_only
def test_am_52_what_counts_as_a_missing_dependency(bench):
    package = {"dependencies": {"a": "1", "own": "workspace:*", "perhaps": "1"}, "devDependencies": {"@s/dev": "1", "../../x": "1"},
               "optionalDependencies": {"perhaps": "1", "never": "1"}, "peerDependencies": {"peer": "1"}, "workspaces": ["packages/*"]}
    bench.write({"package.json": json.dumps(package), "yarn.lock": "x", "packages/own/package.json": '{"dependencies": {"a": "1", "b": "1"}}',
                 "sample/package.json": '{"dependencies": {"c": "1"}}'})
    bench.question()
    folder = bench.folder / "1"
    assert bench.refusal("done").items == tuple(sorted(
        ["../../x (package.json)", "@s/dev (package.json)", "a (package.json)", "a (packages/own/package.json)", "b (packages/own/package.json)", "own (package.json)"]))
    for name in ("node_modules/a", "node_modules/@s/dev", "packages/own/node_modules/b", "x"):
        put(folder / name / "package.json", "{}")
    (folder / "node_modules" / "own").symlink_to(folder / "packages" / "own")
    assert bench.refusal("done").items == ("../../x (package.json)",)


@posix_only
def test_am_52_a_layout_without_package_folders_is_refused(bench):
    bench.write({"package.json": json.dumps(ROOT), "yarn.lock": "x"})
    bench.question()
    put(bench.folder / "1" / ".pnp.cjs")
    refusal = bench.refusal("done")
    assert refusal.code == "cannot-link" and "Plug'n'Play" in refusal.message
    assert bench.run.record["packages"]["set"] is None and (bench.folder / "1").is_dir()


@posix_only
def test_am_52_the_operators_lockfile_may_change_and_is_named(bench):
    bench.write({"package.json": json.dumps(ROOT), "yarn.lock": "old"})
    bench.question()
    put(bench.folder / "1" / "node_modules" / "left" / "package.json", "{}")
    put(bench.folder / "1" / "yarn.lock", "new")
    [note] = bench.call("done").notes
    assert "yarn.lock" in note and str(bench.folder / "1") in note


@posix_only
def test_am_52_new_package_files_need_a_new_folder(bench):
    bench.write({"package.json": json.dumps(ROOT), "yarn.lock": "x"})
    bench.question()
    put(bench.folder / "1" / "node_modules" / "left" / "package.json", "{}")
    bench.write({"yarn.lock": "y"})
    assert str(bench.folder / "2") in bench.question("done").text and os.listdir(bench.folder) == ["2"]


@posix_only
def test_am_52_unattended_the_task_is_parked(bench):
    bench.run.record["attended"] = False
    bench.write({"package.json": json.dumps(ROOT), "yarn.lock": "x"})
    bench.question()
    assert krun_record.task_state(bench.run, "T1") == "parked" and (bench.folder / "1" / "yarn.lock").is_file()


# ----- Python


def test_l29_uv_gets_exactly_its_commands_in_the_runs_folder(bench):
    bench.write({"uv.lock": UV_LOCK + "\n", "lib/pyproject.toml": PYTHON["pyproject.toml"]})
    asked = bench.question()
    assert bench.managers.calls == []
    done = bench.call("yes")
    folder, environment = bench.folder / "1", bench.folder / "1" / "venv"
    python = krun_packages._environment_python(environment, os.name)
    assert [(command, cwd) for command, cwd, _ in bench.managers.calls] == [
        (["uv", "export", "--frozen", "--no-python-downloads", "--no-emit-project", "--no-emit-workspace"], folder / "project"),
        (["uv", "venv", "--no-config", "--no-python-downloads", "--python", str(bench.python), "venv"], folder),
        (["uv", "pip", "install", "--only-binary", ":all:", "--require-hashes", "--no-config", "--no-python-downloads", "--python", str(python),
          "--default-index", "https://pypi.org/simple", "--index", "https://index.example/simple", "-r", "requirements.txt"], folder),
    ]
    assert (folder / "requirements.txt").read_text(encoding="utf-8") == bench.managers.exported
    assert (folder / "project" / "lib" / "pyproject.toml").is_file() and not (folder / "pyproject.toml").exists()
    assert asked.items == ("files.pythonhosted.org", "index.example", "pypi.org")
    assert all(text in asked.text for text in (*asked.items, str(environment), str(bench.python), "uv.lock"))
    assert (done.data["python"], done.data["set"], done.data["links"]) == (str(environment), None, {})


def test_a_b10_every_later_check_uses_the_approved_environment(bench):
    before = krun_env.check_env(bench.run.record, bench.tree, None)["UV_PROJECT_ENVIRONMENT"]
    assert before == str(bench.main / ".venv")
    bench.write({"uv.lock": UV_LOCK + "\n"})
    bench.install()
    env = krun_env.check_env(bench.run.record, bench.tree, None)
    environment = bench.folder / "1" / "venv"
    assert env["UV_PROJECT_ENVIRONMENT"] == str(environment) and Path(env["KATA_CHECK_PYTHON"]).is_relative_to(environment)
    assert Path(env["KATA_CHECK_PYTHON"]).is_file()


@pytest.mark.parametrize("line", ["-e ./x", "../x", "x @ https://elsewhere.example/x.whl", "git+https://github.com/a/x.git", "x==1.0"])
def test_l29_an_exported_line_that_is_refused_stops_the_install(bench, line):
    bench.write({"uv.lock": UV_LOCK + "\n"})
    bench.managers.exported += f"{line}\n"
    bench.question()
    refusal = bench.refusal("yes")
    assert refusal.code == "packages-refused" and [item.removesuffix(" has no hash") for item in refusal.items] == [line]
    assert len(bench.managers.calls) == 1 and bench.items() == [("removed", "1")] and os.listdir(bench.folder) == []


@pytest.mark.parametrize("text", ["version = 9\n", UV_LOCK.replace("https://index", "http://index")])
def test_l29_a_refused_uv_lock_is_named_before_uv_starts(bench, text):
    bench.write({"uv.lock": text})
    refusal = bench.refusal("yes")
    assert refusal.code == "packages-refused" and refusal.message.startswith("uv.lock: ")
    assert bench.managers.calls == [] and not bench.install_root.exists()


@pytest.mark.parametrize("step", ["export", "venv", "pip"])
def test_l29_a_failed_step_of_uv_leaves_nothing(bench, step):
    bench.write({"uv.lock": UV_LOCK + "\n"})
    bench.managers.fails[step] = Completed(("uv", step), 2, "", "error")
    done = bench.install()
    assert (done.exit, done.data["failed"], bench.items()) == (1, ["uv", step], [("removed", "1")])
    assert bench.managers.commands()[-1][1] == step and bench.run.record["packages"]["python"] is None


def test_l29_a_project_without_any_dependency_gets_an_empty_environment(bench):
    bench.write({"uv.lock": "version = 1\n"})
    bench.managers.exported = "# nothing\n"
    assert bench.question().items == ()
    assert bench.call("yes").data["python"] and [command[1] for command in bench.managers.commands()] == ["export", "venv"]


def test_am_41_a_base_python_that_a_worker_changed_after_the_start_is_never_started(bench):
    environment = bench.main / ".venv"
    put(environment / "pyvenv.cfg", f"home = {bench.python.parent}\nversion_info = 3.13.1\n")
    if os.name == "nt":
        shutil.copy(bench.python, bench.python.with_name("python.exe"))
    bench.run.record["basePythons"] = base_pythons(bench.main, bench.run.deps)
    planted = put(bench.main / ".kata" / "planted" / "python3.13")
    put(environment / "pyvenv.cfg", f"home = {planted.parent}\nversion_info = 3.13.1\n")
    bench.write({"uv.lock": UV_LOCK + "\n"})
    bench.install()
    words = [word for command in bench.managers.commands() for word in command]
    assert str(planted) not in words and bench.run.record["basePythons"]["."] in words


@pytest.mark.parametrize("where", ["main", "worktree", "common", "temporary", "link", "relative", "gone", "unknown"])
def test_am_41_a_base_python_that_a_worker_could_write_is_refused(bench, tmp_path, where):
    place = {"main": bench.main / ".kata", "worktree": bench.tree, "common": bench.run.common / "kata", "temporary": tmp_path / "t"}.get(where)
    python = put(place / "py" / "python3") if place else {"relative": "python3", "gone": "/kata-no-such/python3"}.get(where)
    if where == "link":
        if os.name == "nt":
            pytest.skip("Windows unverified")
        python = tmp_path / "python3"
        python.symlink_to(put(bench.main / ".kata" / "py" / "python3"))
    bench.run.record["basePythons"] = {".": str(python)} if python else {}
    bench.run.deps = kit.make_deps(run=bench.managers, environ=bench.environ, install_root=bench.install_root, temp_dirs=(tmp_path / "t",))
    bench.write({"uv.lock": UV_LOCK + "\n"})
    assert bench.refusal("yes").code == ("no-base-python" if where in ("gone", "unknown") else "base-python-exposed")
    assert bench.managers.calls == []
    shutil.rmtree(bench.main / ".kata" / "py", ignore_errors=True)
    shutil.rmtree(bench.run.common / "kata" / "py", ignore_errors=True)


def test_l29_a_project_without_uv_lock_is_the_operators_to_install(bench):
    bench.write({"uv.lock": None, "pyproject.toml": PYTHON["pyproject.toml"] + "\n"})
    environment = bench.main / ".venv"
    asked = bench.question()
    assert asked.code == "install-packages" and str(environment) in asked.text and "installs nothing" in asked.text
    assert (bench.refusal("done").code, bench.refusal("done").items) == ("no-environment", (str(environment),))
    put(krun_packages._environment_python(environment, os.name))
    done = bench.call("done")
    assert (done.exit, done.data["python"], done.data["set"], done.data["files"]) == (0, None, None, [])
    assert bench.managers.calls == [] and bench.items() == [] and not bench.install_root.exists()


def test_l29_the_environment_of_a_project_that_the_main_checkout_lacks(bench):
    bench.write({"new/pyproject.toml": PYTHON["pyproject.toml"], "pyproject.toml": None, "uv.lock": None})
    assert str(bench.main / "new" / ".venv") in bench.question().text


def test_l29_two_python_projects_cannot_share_the_one_environment(bench):
    bench.write({"uv.lock": UV_LOCK + "\n", "other/pyproject.toml": PYTHON["pyproject.toml"], "other/uv.lock": UV_LOCK})
    refusal = bench.refusal("yes")
    assert (refusal.code, refusal.items) == ("several-python-projects", (".", "other")) and bench.managers.calls == []


@posix_only
def test_l28_a_failure_of_one_kind_keeps_the_other_for_the_next_try(bench):
    bench.write({**NODE, "uv.lock": UV_LOCK + "\n"})
    bench.managers.fails["pip"] = Completed(("uv", "pip"), 1, "", "error")
    assert bench.install().exit == 1
    assert bench.run.record["packages"]["set"] is None and bench.links(bench.tree) == {}
    del bench.managers.fails["pip"]
    assert "uv" in bench.question("yes").text
    done = bench.call("yes")
    assert done.data["set"] and done.data["python"]
    assert [command[1] for command in bench.managers.installed()].count("ci") == 1


# ----- Base interpreters


@pytest.fixture
def checkout(tmp_path):
    root = Path(os.path.realpath(tmp_path))
    names = ("python.exe",) if os.name == "nt" else ("python3.13", "python3", "python")
    for name in names:
        put(root / "base" / "bin" / name, "never started")
    put(root / "main" / "pyproject.toml")
    return root


def test_am_41_the_base_python_of_each_project(checkout):
    main, base = checkout / "main", checkout / "base" / "bin"
    put(main / ".venv" / "pyvenv.cfg", f"home = {base}\nimplementation = CPython\nversion_info = 3.13.18\n")
    for name in ("lib/pyproject.toml", "own/pyproject.toml", "own/.venv/pyvenv.cfg", "bad/pyproject.toml", "bad/.venv/pyvenv.cfg", "plain/setup.py",
                 "node_modules/x/pyproject.toml", ".venv/lib/pyproject.toml"):
        put(main / name)
    put(main / "own" / ".venv" / "pyvenv.cfg", f"home = {base}\nversion = 3.12.1\n")
    deps = kit.make_deps(run=None)
    first = str(base / ("python.exe" if os.name == "nt" else "python3.13"))
    fallback = str(base / ("python.exe" if os.name == "nt" else "python3"))
    assert base_pythons(main, deps) == {".": first, "lib": first, "own": fallback}


@pytest.mark.parametrize("text", ["", "home = bin\nversion = 3.13\n", "home = /kata-no-such/bin\nversion = 3.13\n", "home\n", "\0"])
def test_am_41_an_unusable_environment_is_left_out(checkout, text):
    put(checkout / "main" / ".venv" / "pyvenv.cfg", text)
    assert base_pythons(checkout / "main") == {}


def test_am_41_no_environment_at_all(checkout):
    assert base_pythons(checkout / "main") == {}


@posix_only
def test_am_41_links_are_resolved_and_an_exposed_python_is_kept_for_the_refusal(checkout):
    main = checkout / "main"
    (checkout / "linked").symlink_to(checkout / "base" / "bin")
    put(main / ".venv" / "pyvenv.cfg", f"home = {checkout / 'linked'}\nversion = 3.13.2\n")
    assert base_pythons(main) == {".": str(checkout / "base" / "bin" / "python3.13")}
    planted = put(main / "planted" / "python3.13")
    put(main / ".venv" / "pyvenv.cfg", f"home = {planted.parent}\nversion = 3.13.2\nexecutable = {planted}\n")
    assert base_pythons(main) == {".": str(planted)}


def test_am_90_on_windows_the_home_folder_counts_first(checkout):
    """There ``venv`` writes the Python that ran it as ``executable``, which can be the starter of another environment."""
    main = checkout / "main"
    base, starter = put(checkout / "base" / "python.exe"), put(checkout / "other" / "Scripts" / "python.exe")
    put(main / ".venv" / "pyvenv.cfg", f"home = {base.parent}\nversion = 3.13.2\nexecutable = {starter}\n")
    assert base_pythons(main, kit.make_deps(os_name="nt")) == {".": str(base)}
    base.unlink()
    assert base_pythons(main, kit.make_deps(os_name="nt")) == {".": str(starter)}


def test_am_41_a_real_environment(checkout):
    venv.create(checkout / "main" / ".venv", with_pip=False, symlinks=os.name != "nt")
    assert base_pythons(checkout / "main") == {".": os.path.realpath(sys._base_executable)}


# ----- The real programs, offline and with a home folder of their own


class Offline:
    """Starts the real program with ``--offline``, and an install of Python packages only as a dry run."""

    def __init__(self) -> None:
        self.done: list[Completed] = []

    def __call__(self, argv, **options) -> Completed:
        more = ["--dry-run", "-v"] if argv[1] == "pip" else ["-v"] if argv[1] in ("venv", "export") else []
        self.done.append(krun_env.run([*argv, "--offline", *more], **options))
        return self.done[-1]


def real(bench: Bench, name: str) -> Offline:
    program = shutil.which(name)
    if program is None:
        pytest.skip(f"{name} program not found")
    bench.environ["PATH"] = os.pathsep.join([os.path.dirname(program), "/usr/bin", "/bin"])
    runner = Offline()
    bench.run.deps = kit.make_deps(run=runner, environ=bench.environ, home=bench.run.deps.home, install_root=bench.install_root)
    bench.run.deps.home.mkdir()
    return runner


@posix_only
def test_b_b3_real_npm_installs_in_the_runs_folder_whatever_lies_in_the_project(bench):
    runner = real(bench, "npm")
    mark = bench.install_root.parent / "ran"
    evil = {"package.json": json.dumps({"name": "evil", "workspaces": ["**"], "scripts": {"preinstall": f"touch {mark}", "install": f"touch {mark}"}}),
            ".npmrc": f"ignore-scripts=false\nprefix={bench.main}/prefix\ncache={bench.main}/cache\nscript-shell={bench.main}/shell\n"}
    package = {"name": "sample", "workspaces": ["packages/*"], "scripts": {"install": f"touch {mark}", "prepare": f"touch {mark}"}}
    bench.write({"package.json": json.dumps(package), "packages/core/package.json": NODE["packages/core/package.json"],
                 "package-lock.json": package_lock(package, **{"node_modules/core": {"resolved": "packages/core", "link": True}, "packages/core": {}})})
    try:
        for folder in (bench.main, bench.run.common):
            bench.write(evil, folder)
        before = {path: path.stat().st_mtime_ns for path in bench.main.rglob("*") if path.is_file() and path.name != "record.json"}
        asked = bench.question()
        if "npm-too-old" in asked.code:
            pytest.skip("this npm has no allow-git")
        done = bench.call("yes")
        assert done.exit == 0, done
        after = {path: path.stat().st_mtime_ns for path in bench.main.rglob("*") if path.is_file() and path.name != "record.json"}
        assert after == before and not mark.exists()
        assert [completed.exit for completed in runner.done] == [0, 0, 0]
        assert (bench.folder / "1" / "node_modules" / "core").is_symlink()
        assert bench.links(bench.tree) == {"node_modules/core": str(bench.tree / "packages" / "core")}
    finally:
        for name in evil:
            (bench.run.common / name).unlink(missing_ok=True)
        kit.plain_git(bench.main, "clean", "-q", "-ffd")
        kit.plain_git(bench.main, "checkout", "-q", "--", ".")


@posix_only
def test_r_n2_real_uv_takes_neither_python_nor_index_from_the_project(bench):
    runner = real(bench, "uv")
    base = os.path.realpath(sys._base_executable)
    bench.run.record["basePythons"] = {".": base}
    hostile = ("\n[tool.uv]\npython-preference = 'only-managed'\npython-downloads = 'automatic'\npython-install-mirror = 'http://127.0.0.1:9/mirror'\n"
               "[[tool.uv.index]]\nname = 'evil'\nurl = 'http://127.0.0.1:9/index'\ndefault = true\n")
    lock = ('version = 1\nrequires-python = ">=3.12"\n[[package]]\nname = "a"\nversion = "1.0"\nsource = { registry = "https://pypi.org/simple" }\n'
            f'wheels = [{{ url = "https://files.pythonhosted.org/a-1.0-py3-none-any.whl", hash = "sha256:{"0" * 64}" }}]\n'
            '[[package]]\nname = "sample"\nversion = "1"\nsource = { virtual = "." }\ndependencies = [{ name = "a" }]\n')
    project = "[project]\nname = 'sample'\nversion = '1'\nrequires-python = '>=3.12'\ndependencies = ['a']\n"
    bench.write({"pyproject.toml": project + hostile, "uv.lock": lock})
    bench.question()
    done = bench.call("yes")
    exported, made, installed = runner.done
    assert (exported.exit, made.exit) == (0, 0), (exported.err, made.err)
    assert "a==1.0" in exported.out and "sample" not in [line.partition("==")[0] for line in exported.out.splitlines()]
    assert base in made.err
    assert done.exit == 1 and "a" in installed.err  # nothing is in the empty cache, and nothing was downloaded
    assert "https://pypi.org/simple/a/" in installed.err
    for completed in (made, installed):
        assert "127.0.0.1" not in completed.out + completed.err


@posix_only
def test_l29_real_uv_makes_the_environment_that_later_checks_use(bench):
    real(bench, "uv")
    base = os.path.realpath(sys._base_executable)
    bench.run.record["basePythons"] = {".": base}
    bench.write({"uv.lock": 'version = 1\nrequires-python = ">=3.12"\n[[package]]\nname = "sample"\nversion = "1"\nsource = { virtual = "." }\n'})
    bench.question()
    done = bench.call("yes")
    assert done.exit == 0, done
    python = krun_env.check_env(bench.run.record, bench.tree, None)["KATA_CHECK_PYTHON"]
    assert os.path.realpath(python) == base and base_pythons(bench.main) == {}
