"""Where the environment's Python would load the project's modules from (codex-host-parity DESIGN L29, L23, D34).

The environments are real ones, made with ``venv`` and without any package. ``codex`` is a recorded runner that confines
nothing, except in the ``codex_local`` tests at the end.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import venv
from pathlib import Path

import krun_env
import krun_packages
import krun_runkit
import krun_testkit as kit
import pytest
from krun_env import Completed, Refusal
from krun_packages import import_origins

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
            strict = argv[argv.index("--probe") + 1] == "strict"
            report = {**kit.PROBE_PASS, **({"local": None, "proxy": None} if strict else {})}
            return Completed(tuple(argv), 0, json.dumps(report), "")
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


def test_l29_the_look_up_runs_in_the_strict_sandbox(make):
    project = make()
    assert project.problems() == []
    [command] = project.runner.commands
    before, after = command[:command.index("--")], command[command.index("--") + 1:]
    assert before[1:] == ["sandbox", "-C", str(project.root), "-P", ":workspace"]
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
    # "src.one" and "libs.other.tool" are no names. "leaf" is one because L29 also puts "src/space/deep" on the path.
    assert names(tmp_path) == {"setup", "one", "pkg", "space.deep.leaf", "leaf", "space.loose", "tool"}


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
        "pkg": ("module-not-found", str(project.root / "src/space/deep/pkg/__init__.py")),  # see L29's source folders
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


def test_l29_a_module_with_a_built_in_name_can_never_be_loaded(make, monkeypatch):
    project = make({"pyproject.toml": "", "src/sys.py": MARKED})
    monkeypatch.chdir(project.root)  # "built-in" is no file in the current folder
    assert project.found() == {"sys": ("origin-outside", "built-in")}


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
    asked = [command[command.index("-c") + 4:] for command in project.runner.commands]
    assert asked == [["a" * 20], ["bbbbb", "cccccc"], ["ddddd"]]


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
    made = [folder for folder in (ground, *ground.parents) if not folder.exists()]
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
        shutil.rmtree(base)
        for folder in made:
            folder.rmdir()
