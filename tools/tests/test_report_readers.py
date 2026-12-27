"""test_report_readers.py: declared runners, their calls and their reports (L43, A11.5, A11.8, A-B8).

The sample reports in ``fixtures/reports/`` name files below ``/project``. The tests that
start pytest or Vitest do it in a temporary folder.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import report_readers as rr

TOOLS = Path(__file__).resolve().parent.parent
SAMPLES = Path(__file__).resolve().parent / "fixtures" / "reports"
ROOT = Path("/project")
KINDS = ("vitest", "jest")


def sample(kind: str, name: str, **options) -> dict:
    return rr.read(kind, SAMPLES / f"{kind}-{name}.json", ROOT, **options)


def report_path(root: Path, runner_id: str = "web") -> Path:
    return root / ".kata" / "reports" / f"{runner_id}.json"


# ---------------------------------------------------------------------------
# read: Vitest and Jest samples
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_a11_5_good_report(kind):
    assert sample(kind, "good", exit=0) == {
        "tests": {
            "web/a.test.ts::cart > adds an item": "passed",
            "web/a.test.ts::cart > adds an item twice (a+b)": "passed",
            "web/a.test.ts::cart > totals > row 1": "passed",
            "web/a.test.ts::top level": "skipped",
            "web/a.test.ts::later": "skipped",
            "web/b.test.ts::b ok": "passed",
        },
        "passed": 4, "failed": 0, "skipped": 2,
    }


@pytest.mark.parametrize("kind", KINDS)
def test_a11_5_failing_report_agrees_with_a_failing_exit_code(kind):
    report = sample(kind, "failing", exit=1)
    assert report["tests"] == {
        "web/a.test.ts::cart > adds an item": "failed",
        "web/a.test.ts::top level": "passed",
    }
    assert (report["passed"], report["failed"], report["skipped"]) == (1, 1, 0)


@pytest.mark.parametrize("kind", KINDS)
def test_a11_5_same_name_is_judged_together_and_every_test_is_counted(kind):
    report = sample(kind, "duplicates", exit=1)
    assert report["tests"] == {
        "web/a.test.ts::cart > adds an item": "failed",  # failed first, passed second
        "web/a.test.ts::cart > other": "passed",  # passed first, skipped second
    }
    assert (report["passed"], report["failed"], report["skipped"]) == (2, 1, 1)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name, options, words", [
    ("malformed", {}, "not readable JSON"),
    ("missing", {}, "wrote no report"),
    ("empty", {}, "zero tests"),
    ("empty", {"exit": 0}, "zero tests"),
    ("empty", {"exit": 1, "may_be_empty": True}, "no failed test"),
    ("failing", {"exit": 0}, "exit code 0, but .* 1 failed"),
    ("good", {"exit": 1}, "exit code 1, but .* no failed test"),
    ("broken-file", {"exit": 1}, r"failed outside any test.*: web/a\.test\.ts$"),
    ("good", {"file": "web/other.test.ts"}, r"zero tests for web/other\.test\.ts"),
])
def test_a11_5_report_that_cannot_count_is_refused(kind, name, options, words):
    with pytest.raises(rr.ReportError, match=words):
        sample(kind, name, **options)


def test_a11_5_empty_is_allowed_only_where_the_call_says_so():
    assert sample("vitest", "empty", exit=0, may_be_empty=True)["tests"] == {}


def _one_test(**changes) -> dict:
    test = {"ancestorTitles": [], "title": "t", "status": "passed", **changes.pop("test", {})}
    suite = {"name": "/project/a.test.ts", "status": "passed", "assertionResults": [test], **changes}
    return {"testResults": [suite]}


@pytest.mark.parametrize("kind, data", [
    ("vitest", []),
    ("vitest", {}),
    ("vitest", {"testResults": [None]}),
    ("vitest", _one_test(test={"status": "exploded"})),
    ("vitest", _one_test(test={"title": None})),
    ("vitest", _one_test(assertionResults=None)),
    ("vitest", _one_test(name="/elsewhere/a.test.ts")),
    ("pytest", {"tests": {"a.py::t": "exploded"}, "errors": []}),
    ("pytest", {"tests": ["a.py::t"], "errors": []}),
    ("pytest", {"tests": {"a.py::t": "passed"}}),
])
def test_a11_5_wrong_shape_is_refused(tmp_path, kind, data):
    path = tmp_path / "r.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(rr.ReportError, match="malformed|outside the project"):
        rr.read(kind, path, ROOT)


def test_a11_5_not_utf8_is_refused(tmp_path):
    (tmp_path / "r.json").write_bytes(b"\xff\xfe")
    with pytest.raises(rr.ReportError):
        rr.read("vitest", tmp_path / "r.json", ROOT)


def test_a11_5_full_name_of_the_report_is_not_used(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps(_one_test(test={"ancestorTitles": ["a"], "fullName": "wrong"})), encoding="utf-8")
    assert list(rr.read("vitest", path, ROOT)["tests"]) == ["a.test.ts::a > t"]


def test_a11_5_linked_root_gives_the_same_ids(tmp_path):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    link.symlink_to(real)
    path = tmp_path / "r.json"
    for name in (real / "a.test.ts", link / "a.test.ts"):
        path.write_text(json.dumps(_one_test(name=str(name))), encoding="utf-8")
        assert list(rr.read("vitest", path, link)["tests"]) == ["a.test.ts::t"]


def test_a11_5_file_option_drops_other_files_after_the_exit_code_was_compared():
    # The failed test is in b.test.ts. For a.test.ts alone, exit code 1 would look wrong.
    with pytest.raises(rr.ReportError, match="exit code 1"):
        sample("vitest", "good", exit=1, file="web/a.test.ts")
    report = sample("vitest", "good", exit=0, file="web/b.test.ts")
    assert report == {"tests": {"web/b.test.ts::b ok": "passed"}, "passed": 1, "failed": 0, "skipped": 0}


def test_a11_5_failure_in_another_file_does_not_break_a_call_for_one_file(tmp_path):
    data = _one_test()
    data["testResults"] += _one_test(name="/project/aa.test.ts", status="failed", test={"status": "failed"})["testResults"]
    path = tmp_path / "r.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert rr.read("vitest", path, ROOT, exit=1, file="a.test.ts")["tests"] == {"a.test.ts::t": "passed"}


# ---------------------------------------------------------------------------
# merge
# ---------------------------------------------------------------------------


def test_a11_5_merge_adds_counts_and_judges_a_shared_id_together():
    first = {"tests": {"a::t": "failed", "a::u": "skipped"}, "passed": 0, "failed": 1, "skipped": 1}
    second = {"tests": {"a::t": "passed", "b::t": "passed"}, "passed": 2, "failed": 0, "skipped": 0}
    expected = {
        "tests": {"a::t": "failed", "a::u": "skipped", "b::t": "passed"}, "passed": 2, "failed": 1, "skipped": 1,
    }
    assert rr.merge([first, second]) == rr.merge([second, first]) == expected
    assert rr.merge([]) == {"tests": {}, "passed": 0, "failed": 0, "skipped": 0}


# ---------------------------------------------------------------------------
# skip_pattern
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("names, pattern", [
    (["top level"], "^(?! ?(?:top level)$)"),
    (["cart > adds an item"], "^(?! ?(?:cart(?: > | )adds an item)$)"),
    (["a", "b > c"], "^(?! ?(?:a|b(?: > | )c)$)"),
    ([r"x \^$.*+?()[]{}|/ y"], r"^(?! ?(?:x \\\^\$\.\*\+\?\(\)\[\]\{\}\|\/ y)$)"),
    (["50% off - it's #1, \"ok\""], "^(?! ?(?:50% off - it's #1, \"ok\")$)"),
])
def test_a11_5_skip_pattern_text(names, pattern):
    assert rr.skip_pattern(names) == pattern


@pytest.mark.parametrize("skipped, neighbours", [
    (["top level"], ["top level 2", "the top level", "top"]),
    (["cart > adds an item"], ["cart > adds an item twice (a+b)", "shop > cart > adds an item", "adds an item"]),
    (["cart > adds (a+b) [x] $1.0/2 | {c}?*^\\"], ["cart > adds (a+b) [x] $1.0/2 ", "cart > adds aab"]),
    (["cart > row 1"], ["cart > row 2", "cart > row 10", "cart > row 11"]),
    (["cart > row 1", "top level"], ["cart > row 2", "cart > top level"]),
])
def test_a11_5_skip_pattern_leaves_out_exactly_the_named_tests(skipped, neighbours):
    pattern = re.compile(rr.skip_pattern(skipped))
    # Vitest 5 joins with " > ", older Vitest and Jest with a space, some with a space in front.
    forms = (lambda n: n, lambda n: n.replace(" > ", " "), lambda n: " " + n.replace(" > ", " "))
    for form in forms:
        assert not [name for name in skipped if pattern.search(form(name))]
        assert not [name for name in neighbours if not pattern.search(form(name))]


def test_a11_5_skip_pattern_needs_a_name():
    with pytest.raises(ValueError):
        rr.skip_pattern([])


# ---------------------------------------------------------------------------
# invocations
# ---------------------------------------------------------------------------


@pytest.fixture
def project(tmp_path) -> Path:
    for name in ("web/a.test.ts", "web/b.test.ts", "web/[id] (x).test.ts", "api/a.test.ts", "web/test_x.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    return tmp_path.resolve()


VITEST = {"id": "web", "kind": "vitest", "command": ["npx", "vitest", "run"], "cwd": "web"}
JEST = {"id": "web", "kind": "jest", "command": ["npx", "jest"], "cwd": "web"}


def test_a11_5_calls_without_skips(project):
    path = report_path(project)
    assert rr.invocations(VITEST, path) == [
        rr.Call(["npx", "vitest", "run", "--reporter=json", f"--outputFile={path}"], {}, path)
    ]
    assert rr.invocations(JEST, path) == [rr.Call(["npx", "jest", "--json", f"--outputFile={path}"], {}, path)]
    assert VITEST["command"] == ["npx", "vitest", "run"]


def test_a11_5_vitest_calls_with_skips(project):
    path = report_path(project)
    skips = ["web/b.test.ts::b ok", "web/[id] (x).test.ts::cart > row 1", "web/b.test.ts::a"]
    rest, first, second = rr.invocations(VITEST, path, skips)
    folder = project.as_posix()
    assert rest.argv == [
        "npx", "vitest", "run", "--exclude", rf"{folder}/web/\[id\] \(x\).test.ts",
        "--exclude", f"{folder}/web/b.test.ts", "--passWithNoTests", "--reporter=json", f"--outputFile={path}",
    ]
    assert (rest.report, rest.file, rest.may_be_empty) == (path, None, True)
    one = path.with_name("web~1.json")
    assert first.argv == [
        "npx", "vitest", "run", f"{folder}/web/[id] (x).test.ts", "-t", rr.skip_pattern(["cart > row 1"]),
        "--reporter=json", f"--outputFile={one}",
    ]
    assert (first.report, first.file, first.may_be_empty) == (one, "web/[id] (x).test.ts", False)
    assert second.argv[3:6] == [f"{folder}/web/b.test.ts", "-t", rr.skip_pattern(["a", "b ok"])]
    assert (second.report, second.file) == (path.with_name("web~2.json"), "web/b.test.ts")


def test_a11_5_jest_calls_with_skips(project):
    path = report_path(project)
    rest, one = rr.invocations(JEST, path, ["web/a.test.ts::cart > adds an item"])
    file = (project / "web/a.test.ts").as_posix()
    ignored = [arg.split("=", 1)[1] for arg in rest.argv if arg.startswith("--testPathIgnorePatterns=")]
    assert [bool(re.search(ignored[1], text)) for text in (file, file + "x", "/other" + file)] == [True, False, False]
    assert ignored[0] == "/node_modules/"  # the default of Jest, which the option replaces
    assert rest.argv[-3:] == ["--passWithNoTests", "--json", f"--outputFile={path}"]
    assert one.argv == [
        "npx", "jest", "--runTestsByPath", file, "-t", rr.skip_pattern(["cart > adds an item"]),
        "--json", f"--outputFile={path.with_name('web~1.json')}",
    ]


def test_a11_5_ids_of_other_runners_and_lost_files_make_no_call(project):
    skips = ["web/gone.test.ts::t", "api/a.test.ts::t", "web/test_x.py::t", "web/a.test.ts"]
    assert len(rr.invocations(VITEST, report_path(project), skips)) == 1
    assert len(rr.invocations({**VITEST, "cwd": "api"}, report_path(project), skips)) == 2
    no_cwd = {key: value for key, value in VITEST.items() if key != "cwd"}
    assert len(rr.invocations(no_cwd, report_path(project), skips)) == 2


def test_a_b8_pytest_call_keeps_the_command_and_sets_three_variables(project):
    path = report_path(project)
    for command in ("uv run pytest -q", ["pytest", "-q"]):
        [call] = rr.invocations({"id": "t", "kind": "pytest", "command": command}, path, ["b::t", "a::t", "a::t"])
        assert call.argv == command
        assert call.env == {
            "PYTEST_ADDOPTS": "-p kata_pytest_report",
            "KATA_PYTEST_REPORT": str(path),
            "KATA_PYTEST_SKIP": '["a::t", "b::t"]',
        }


def test_a11_5_other_runs_as_written(project):
    path = report_path(project)
    assert rr.invocations({"id": "x", "kind": "other", "command": "make test"}, path) == [
        rr.Call("make test", {}, path)
    ]


@pytest.mark.parametrize("path", [
    "/project/web.json", "/project/.kata/web.json", "/project/reports/web.json",
    "/project/.kata/reports/../web.json", "/project/.kata/reports/sub/web.json", ".kata/reports/web.json",
])
@pytest.mark.parametrize("kind", ["vitest", "jest", "pytest", "other"])
def test_a11_5_report_outside_the_reports_folder_is_not_possible(kind, path):
    with pytest.raises(ValueError, match="belongs in"):
        rr.invocations({"id": "web", "kind": kind, "command": ["x"]}, Path(path))


def test_a11_5_unknown_kind_is_refused(project):
    with pytest.raises(ValueError, match="unknown runner kind"):
        rr.invocations({"id": "web", "kind": "mocha", "command": ["x"]}, report_path(project))


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------


def _calls(*samples: tuple[str, str | None, bool]) -> list[rr.Call]:
    return [
        rr.Call([], {}, SAMPLES / f"vitest-{name}.json", file=file, may_be_empty=empty)
        for name, file, empty in samples
    ]


def test_a11_5_collect_merges_and_allows_an_empty_rest():
    report = rr.collect(VITEST, _calls(("empty", None, True), ("good", "web/a.test.ts", False)), [0, 0], ROOT,
                        ["web/a.test.ts::top level"])
    assert (report["passed"], report["failed"], report["skipped"]) == (3, 0, 2)


def test_a11_5_collect_refuses_a_skipped_test_that_ran():
    for name, code, test in (("good", 0, "cart > adds an item"), ("failing", 1, "cart > adds an item")):
        with pytest.raises(rr.ReportError, match="ran anyway: web/a.test.ts::cart > adds an item"):
            rr.collect(VITEST, _calls((name, None, False)), [code], ROOT, [f"web/a.test.ts::{test}"])


def test_a11_5_collect_refuses_a_total_of_zero_and_a_lost_exit_code():
    with pytest.raises(rr.ReportError, match="zero tests"):
        rr.collect(VITEST, _calls(("empty", None, True)), [0], ROOT)
    with pytest.raises(ValueError):
        rr.collect(VITEST, _calls(("good", None, False)), [], ROOT)


def test_a11_5_collect_uses_every_exit_code():
    with pytest.raises(rr.ReportError, match="exit code 1"):
        rr.collect(VITEST, _calls(("good", None, False), ("good", "web/a.test.ts", False)), [0, 1], ROOT)


# ---------------------------------------------------------------------------
# The pytest plugin, with a real pytest
# ---------------------------------------------------------------------------


def run_pytest(root: Path, skips=(), *options: str) -> tuple[subprocess.CompletedProcess, Path]:
    path = report_path(root, "py")
    path.unlink(missing_ok=True)
    runner = {"id": "py", "kind": "pytest", "command": [sys.executable, "-m", "pytest", "-q", *options]}
    [call] = rr.invocations(runner, path, skips)
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "KATA_", "COV_"))}
    env |= {"PYTHONPATH": str(TOOLS / "pytest_plugin"), "PYTHONDONTWRITEBYTECODE": "1", **call.env}
    done = subprocess.run(call.argv, cwd=root, env=env, capture_output=True, text=True, timeout=120)
    return done, path


def pytest_report(root: Path, skips=(), *options: str) -> dict:
    done, path = run_pytest(root, skips, *options)
    try:
        return rr.collect({"kind": "pytest"}, [rr.Call([], {}, path)], [done.returncode], root, skips)
    except rr.ReportError as exc:
        raise rr.ReportError(f"{exc}\n{done.stdout}{done.stderr}") from None


@pytest.fixture
def py_project(tmp_path) -> Path:
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = -p no:cacheprovider\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(
        "import pytest\n"
        "def test_add(): assert False\n"
        "def test_add_more(): pass\n"
        "@pytest.mark.parametrize('x', ['a', 'ab', 'b::c'])\n"
        "def test_q(x): pass\n"
        "class TestK:\n"
        "    def test_add(self): pass\n",
        encoding="utf-8",
    )
    return tmp_path


ALL = {
    "tests/test_a.py::test_add": "failed",
    "tests/test_a.py::test_add_more": "passed",
    "tests/test_a.py::test_q[a]": "passed",
    "tests/test_a.py::test_q[ab]": "passed",
    "tests/test_a.py::test_q[b::c]": "passed",
    "tests/test_a.py::TestK::test_add": "passed",
}


def test_a_b8_report_without_skips(py_project):
    assert pytest_report(py_project) == {"tests": ALL, "passed": 5, "failed": 1, "skipped": 0}


@pytest.mark.parametrize("skips", [
    ["tests/test_a.py::test_add"],  # test_add_more and TestK::test_add still run
    ["tests/test_a.py::test_add", "tests/test_a.py::test_q[a]"],  # test_q[ab] still runs
    ["tests/test_a.py::test_add", "tests/test_a.py::test_q[b::c]"],
])
def test_a_b8_whole_ids_are_left_out_and_nothing_else(py_project, skips):
    left = {test_id: status for test_id, status in ALL.items() if test_id not in skips}
    assert pytest_report(py_project, skips)["tests"] == left


@pytest.mark.parametrize("skip", ["tests/test_a.py::test_q", "tests/test_a.py", "test_add", "tests/test_a.py::test_"])
def test_a_b8_an_id_without_its_row_removes_nothing(py_project, skip):
    assert pytest_report(py_project, [skip])["tests"] == ALL


def test_a_b8_leaving_out_every_test_is_zero_tests(py_project):
    with pytest.raises(rr.ReportError, match="zero tests"):
        pytest_report(py_project, list(ALL))


def test_a11_5_plugin_judges_every_phase(tmp_path):
    (tmp_path / "test_b.py").write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def bad_setup(): raise RuntimeError\n"
        "@pytest.fixture\n"
        "def bad_teardown():\n"
        "    yield\n"
        "    raise RuntimeError\n"
        "def test_setup(bad_setup): pass\n"
        "def test_teardown(bad_teardown): pass\n"
        "def test_inside(): pytest.skip('no')\n"
        "@pytest.mark.skip\n"
        "def test_marked(): pass\n"
        "@pytest.mark.xfail\n"
        "def test_known(): assert False\n"
        "def test_ok(): pass\n"
        "@pytest.fixture\n"
        "def skip_after():\n"
        "    yield\n"
        "    pytest.skip('late')\n"
        "def test_fails_then_skips(skip_after): assert False\n",
        encoding="utf-8",
    )
    assert pytest_report(tmp_path, (), "-p", "no:cacheprovider") == {
        "tests": {
            "test_b.py::test_setup": "failed", "test_b.py::test_teardown": "failed",
            "test_b.py::test_inside": "skipped", "test_b.py::test_marked": "skipped",
            "test_b.py::test_known": "skipped", "test_b.py::test_ok": "passed",
            "test_b.py::test_fails_then_skips": "failed",
        },
        "passed": 1, "failed": 3, "skipped": 3,
    }


@pytest.mark.parametrize("options", [(), ("--continue-on-collection-errors",)])
def test_a11_5_file_that_cannot_be_imported_is_named(py_project, options):
    # With the option, test_add fails by name and would hide the broken file.
    (py_project / "tests" / "test_broken.py").write_text("import no_such_module_here\n", encoding="utf-8")
    with pytest.raises(rr.ReportError, match="could not collect: tests/test_broken.py"):
        pytest_report(py_project, (), *options)


def test_a11_5_no_report_when_pytest_does_not_run(py_project):
    done, path = run_pytest(py_project, (), "--no-such-option")
    assert done.returncode and not path.exists()


def test_a_b8_plugin_removes_its_variables(tmp_path):
    (tmp_path / "test_env.py").write_text(
        "import os\n"
        "def test_env():\n"
        "    assert not {'PYTEST_ADDOPTS', 'KATA_PYTEST_REPORT', 'KATA_PYTEST_SKIP'} & set(os.environ)\n",
        encoding="utf-8",
    )
    assert pytest_report(tmp_path, ["x"], "-p", "no:cacheprovider")["passed"] == 1


def test_a_b8_report_file_has_the_common_shape(py_project):
    _, path = run_pytest(py_project)
    text = path.read_text(encoding="utf-8")
    expected = {"tests": ALL, "passed": 5, "failed": 1, "skipped": 0, "errors": []}
    assert text == json.dumps(expected, indent=2, sort_keys=True) + "\n"


def test_a_b8_xdist_workers_get_the_list(monkeypatch):
    """With stand-ins: pytest-xdist is not installed here."""
    import importlib.util
    from types import SimpleNamespace

    def load():
        spec = importlib.util.spec_from_file_location("plugin_copy", TOOLS / "pytest_plugin" / "kata_pytest_report.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    monkeypatch.setenv("PYTEST_ADDOPTS", "x")
    monkeypatch.setenv("KATA_PYTEST_SKIP", '["a::t"]')
    node = SimpleNamespace(workerinput={})
    load().pytest_configure_node(node)
    assert node.workerinput == {"kata_skip": ["a::t"]}

    gone = []
    config = SimpleNamespace(
        workerinput=node.workerinput, hook=SimpleNamespace(pytest_deselected=lambda items: gone.extend(items))
    )
    items = [SimpleNamespace(nodeid="a::t"), SimpleNamespace(nodeid="a::t2")]
    worker = load()  # a second copy: its variables are gone
    worker.pytest_collection_modifyitems(config, items)
    worker.pytest_sessionfinish()  # only the main process writes a report
    assert ([i.nodeid for i in items], [i.nodeid for i in gone]) == (["a::t2"], ["a::t"])


def test_a_b8_plugin_folder_holds_only_the_plugin():
    names = [path.name for path in (TOOLS / "pytest_plugin").iterdir() if path.name != "__pycache__"]
    assert names == ["kata_pytest_report.py"]


# ---------------------------------------------------------------------------
# A11.8: a real Vitest
# ---------------------------------------------------------------------------

VITEST_PROJECT = os.environ.get("KATA_VITEST_PROJECT")


@pytest.fixture
def vitest_project(tmp_path) -> Path:
    source = Path(VITEST_PROJECT)
    shutil.copy(source / "package.json", tmp_path)
    shutil.copytree(source / "web", tmp_path / "web")
    # Each package is linked, not the folder: Vitest writes its cache into node_modules.
    (tmp_path / "node_modules").mkdir()
    for package in (source / "node_modules").iterdir():
        if not package.name.startswith("."):
            (tmp_path / "node_modules" / package.name).symlink_to(package, target_is_directory=True)
    # Neighbours whose path contains "a.test.ts", and a name with glob characters.
    one = "import {it,expect} from 'vitest'; it('adds an item',()=>{expect(1).toBe(1)})\n"
    (tmp_path / "web" / "sub").mkdir()
    for name in ("aa.test.ts", "sub/a.test.ts", "i.test.ts", "[i].test.ts"):
        (tmp_path / "web" / name).write_text(one, encoding="utf-8")
    return tmp_path


def run_vitest(root: Path, skips=()) -> dict:
    runner = {
        "id": "web", "kind": "vitest", "command": ["node", "../node_modules/vitest/vitest.mjs", "run"], "cwd": "web",
    }
    calls = rr.invocations(runner, report_path(root), skips)
    exits = []
    for call in calls:
        call.report.parent.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(
            call.argv, cwd=root / "web", env={**os.environ, **call.env}, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=120,
        )
        exits.append(done.returncode)
    return rr.collect(runner, calls, exits, root, skips)


@pytest.mark.skipif(not VITEST_PROJECT, reason="KATA_VITEST_PROJECT is not set")
def test_a11_8_real_run_and_real_skip(vitest_project):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    everything = run_vitest(vitest_project)
    cart = "web/a.test.ts::cart > "
    assert everything["tests"] == {
        cart + "adds an item": "failed",
        cart + "adds an item twice (a+b)": "passed",
        cart + "row 1": "passed",
        cart + "row 2": "passed",
        "web/a.test.ts::top level": "passed",
        "web/b.test.ts::b ok": "passed",
        "web/aa.test.ts::adds an item": "passed",
        "web/sub/a.test.ts::adds an item": "passed",
        "web/i.test.ts::adds an item": "passed",
        "web/[i].test.ts::adds an item": "passed",
    }
    assert (everything["passed"], everything["failed"], everything["skipped"]) == (9, 1, 0)

    for skips in (
        [cart + "adds an item"],
        [cart + "adds an item", cart + "adds an item twice (a+b)"],
        [cart + "adds an item", cart + "row 1", "web/[i].test.ts::adds an item"],
    ):
        report = run_vitest(vitest_project, skips)
        assert report["tests"] == {**everything["tests"], **dict.fromkeys(skips, "skipped")}
        assert (report["passed"], report["failed"], report["skipped"]) == (10 - len(skips), 0, len(skips))


@pytest.mark.skipif(not VITEST_PROJECT, reason="KATA_VITEST_PROJECT is not set")
def test_a11_8_every_file_affected_leaves_an_empty_first_call(vitest_project):
    if os.name == "nt":
        pytest.skip("Windows unverified")
    for path in (vitest_project / "web").rglob("*.ts"):
        if path.name != "a.test.ts" or path.parent.name == "sub":
            path.unlink()
    report = run_vitest(vitest_project, ["web/a.test.ts::cart > adds an item"])
    assert (report["passed"], report["failed"], report["skipped"]) == (4, 0, 1)
