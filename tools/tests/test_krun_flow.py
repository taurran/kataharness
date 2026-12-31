"""The whole chain through ``krun.main`` (plan task T25): real Git, the real modules, fake workers and a stand-in for ``codex``.

A scripted conductor does the runs. It decides from the answers of ``krun`` alone: ``data``, ``question``, ``refusal`` and ``notes``. What
an answer does not say, it does not know. The record and Git are read only to compare the end with what should be there.

Every repository lies in one folder of this file, one after the other. So a state can be put aside and put back without changing a
path in it, and a run that several tests begin with is prepared once.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest
import test_krun as krun_kit
from krun_runkit import PLAN_PATH, plan_text
from krun_testkit import codex_calls, plain_git
from test_krun import Answer, Fresh, Installed, install, posix, write

import krun_env
from contract_edges import surface_hash

pytestmark = posix
quiet_machine = krun_kit.quiet_machine  # no program of this machine and no setting of the operator changes an answer

PYTEST = {"id": "py", "kind": "pytest", "command": [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]}
TESTS = {"mode": "essential", "testRunners": [PYTEST]}
IGNORE = ".kata/\n/INTENT.md\n/kata.config\n__pycache__/\n"
GATE = Path(krun_env.__file__).with_name("gate_emit.py")
YES = "yes, do that"
SECOND = "session-2"


def code(name: str, value: int) -> dict[str, str]:
    """A module and its test, as a worker writes them."""
    return {f"{name}.py": f"def {name}():\n    return {value}\n",
            f"test_{name}.py": f"from {name} import {name}\n\n\ndef test_{name}():\n    assert {name}() == {value}\n"}


def owning(name: str, **more: object) -> dict:
    """A task that owns that module and its test, and is checked by the test."""
    return {"ownership": [f"{name}.py", f"test_{name}.py"], "verify": [{"runner": "py", "args": [f"test_{name}.py"]}], **more}


FILES = {".gitignore": IGNORE, **code("base", 1)}
CHAIN = {"A": owning("a"), "B": owning("b", depends_on=["A"]), "C": owning("c", depends_on=["B"]), "D": owning("d")}


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> Installed:
    return install(tmp_path_factory.mktemp("installed"))


@pytest.fixture(scope="module")
def ground(tmp_path_factory) -> Path:
    return Path(os.path.realpath(tmp_path_factory.mktemp("flow")))


class Conductor(Fresh):
    """Calls ``krun`` and keeps the last answer."""

    def __init__(self, top: Path, installed: Installed, capsys, host: str = "codex", files: Mapping[str, str] = FILES, *,
                 tasks: Mapping[str, object], config: Mapping = TESTS) -> None:
        super().__init__(top, installed, capsys, host, files=files)
        # A short search path. ``krun`` looks at each of its folders for every Git call, and nothing else of this machine is needed.
        found = [Path(program).parent for program in map(shutil.which, ("git", "node")) if program]
        path = os.pathsep.join(map(str, dict.fromkeys([self.fake, *found, "/usr/bin", "/bin"])))
        self.deps = replace(self.environ(PATH=path), token=krun_env.DEFAULT_DEPS.token, now=krun_env.DEFAULT_DEPS.now)
        write(self.repo / "INTENT.md", "# Intent\n")
        write(self.repo / "kata.config", json.dumps(config))
        write(self.repo / PLAN_PATH, plan_text(tasks))
        self.edited: list[str] = []  # what the operator changes during the run

    def ask(self, op: str, *argv: object) -> Answer:
        """One call, whatever comes of it. Each one is logged once."""
        answer = self.krun(op, *[str(part) for part in argv])
        assert [(line["op"], line["exit"]) for line in answer.lines] == [(op, answer.exit)], answer.text
        assert answer.exit != 70, answer.text
        return answer

    def do(self, op: str, *argv: object) -> dict:
        """One call that has to work. Returns its ``data``."""
        answer = self.ask(op, *argv)
        assert answer.exit == 0, (op, answer.text)
        return answer.json["data"]

    def refused(self, op: str, *argv: object, code: str) -> dict:
        answer = self.ask(op, *argv)
        assert (answer.exit, answer.code) == (2, code), (op, answer.text)
        return answer.json["refusal"]

    def asked(self, op: str, *argv: object, code: str) -> dict:
        answer = self.ask(op, *argv)
        assert (answer.exit, answer.code) == (3, code), (op, answer.text)
        return answer.json["question"]

    def failed(self, op: str, *argv: object) -> dict:
        answer = self.ask(op, *argv)
        assert answer.exit == 1, (op, answer.text)
        return answer.json["data"]

    # the steps that every run has

    def open(self, **options: object) -> dict:
        """Look, then begin. The commit to start from is the one that ``preflight`` names."""
        seen = self.main("preflight", "--repo", self.repo, "--host", self.host)
        assert seen.exit == 0 and seen.json["data"]["openRuns"] == [], seen.text
        answer = self.begin(start_commit=seen.json["data"]["start"]["commit"], **options)
        assert answer.exit == 0, answer.text
        return answer.json["data"]

    def freeze(self, *more: str) -> dict:
        files = [part for name in (PLAN_PATH, *more) for part in ("--from-main", name)]
        return self.do("commit", "--kind", "freeze", *files, "--message", "docs: freeze the plan")

    def work(self, brief: Mapping, files: Mapping[str, str]) -> list[str]:
        """The worker: it writes its files in the worktree that it was given, and reports their names."""
        for name, text in files.items():
            write(Path(brief["path"]) / name, text)
        return sorted(files)

    def finish(self, brief: Mapping, files: Iterable[str]) -> dict:
        """Its worker has reported: note that, then check and commit the reported files."""
        assert self.do("task-stopped", "--task", brief["task"])["state"] == "unverified"
        return self.commit_task(brief, files)

    def commit_task(self, brief: Mapping, files: Iterable[str]) -> dict:
        named = [part for name in files for part in ("--file", name)]
        return self.do("task-commit", "--task", brief["task"], *named, "--message", f"feat: {brief['task']}")

    def build(self, task: str, files: Mapping[str, str], *more: object) -> dict:
        """One task from its start to its passed integration check."""
        brief = self.do("task-start", "--task", task, *more)
        self.finish(brief, self.work(brief, files))
        self.do("integrate", "--task", task)
        assert self.do("integration-check")["tasks"][task] == "merged-and-checked"
        return brief

    def evaluate(self, verdict: str = "PASS", *more: str) -> Answer:
        number = self.do("fingerprint", "--role", "evaluator")["fingerprint"]
        self.ask("check", "--level", "evaluation", "--fingerprint", number)
        return self.ask("verdict", "--fingerprint", number, "--evaluator", verdict, *more)

    def close_out(self, *, kept: int = 0) -> dict:
        """The report, the two steps of the cleanup, and what has to be true of a repository afterwards."""
        place = self.do("status")["integration"]["path"]
        report = f".planning/specs/{self.run_id}/CLOSEOUT.md"
        write(Path(place) / report, "# Closeout\n")
        self.do("commit", "--kind", "closeout", "--file", report, "--message", "docs: closeout")
        self.do("sweep")
        done = self.do("close")
        assert done["lock"] == "released" and done["unexplained"] == [] and done["references"] == [], done
        assert len([one for one in done["kept"] if one["type"] != "safety-copy"]) == kept, done["kept"]
        assert self.do("status")["open"] is False
        self.clean(worktrees=kept)
        return done

    def clean(self, *, worktrees: int = 0) -> None:
        """No worktree, no temporary copy, no push block, and the operator's checkout as it was."""
        assert plain_git(self.repo, "worktree", "list").count("\n") == worktrees
        assert [path for path in (self.repo / ".kata" / "worktrees").rglob("*") if path.is_file()] == [] or worktrees
        assert not list(self.deps.install_root.glob("checks/*/*")) and not (self.common / "hooks" / "pre-push").exists()
        assert list((self.common / "kata" / "locks").iterdir()) == []
        assert plain_git(self.repo, "rev-parse", "HEAD") == self.head and plain_git(self.repo, "status", "--porcelain").split() == [
            *[part for name in self.edited for part in ("M", name)], "??", f"{Path(PLAN_PATH).parts[0]}/"]

    def merges(self) -> list[str]:
        """The tasks in the order in which the integration branch got them."""
        listing = plain_git(self.repo, "log", "--reverse", "--merges", "--format=%s", f"kata/{self.run_id}/integration")
        return [line.split()[2].rstrip(",") for line in listing.splitlines()]

    def shown(self, name: str) -> str:
        """A file as the integration branch has it."""
        return plain_git(self.repo, "show", f"kata/{self.run_id}/integration:{name}") + "\n"


def clear(ground: Path, installed: Installed) -> None:
    """Nothing of an earlier test, also not of one that failed halfway."""
    for folder in (ground / "run", installed.root / "checks"):
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def conduct(ground, installed, capsys) -> Callable[..., Conductor]:
    """Makes a repository with a conductor. The folder is the same for every test, and empty at its start."""
    def make(**options: object) -> Conductor:
        clear(ground, installed)
        return Conductor(ground / "run", installed, capsys, **options)
    return make


# --------------------------------------------------------------------------- #
# A run without trouble (A1.1, A12.1)
# --------------------------------------------------------------------------- #


def test_a1_1_a_then_b_then_c_with_d_beside_them_and_a12_1_nothing_left(conduct):
    kit = conduct(tasks=CHAIN)
    kit.open()
    start = kit.do("start-checks", "--plan", PLAN_PATH)
    assert start["startingCheck"]["done"] and start["startingCheck"]["failed"] == []
    kit.freeze()
    first, beside = kit.do("task-start", "--task", "A"), kit.do("task-start", "--task", "D")
    assert first["ownedFiles"] == ["a.py", "test_a.py"] and first["path"] != beside["path"] and first["base"] == beside["base"]
    waiting = kit.refused("task-start", "--task", "B", code="dependency-not-done")
    assert waiting["items"] == ["A"]
    kit.finish(first, kit.work(first, code("a", 1)))
    kit.do("integrate", "--task", "A")
    kit.refused("task-start", "--task", "B", code="dependency-not-done")
    checked = kit.do("integration-check")
    assert checked["tasks"] == {"A": "merged-and-checked"} and [one["path"] for one in checked["removed"]] == [first["path"]]
    assert not Path(first["path"]).exists() and Path(beside["path"]).exists()  # D is not finished
    second = kit.do("task-start", "--task", "B")
    kit.finish(second, kit.work(second, code("b", 2)))
    kit.finish(beside, kit.work(beside, code("d", 4)))
    kit.do("integrate", "--task", "B")
    kit.refused("integrate", "--task", "D", code="integration-pending")
    kit.do("integration-check")
    kit.do("integrate", "--task", "D")
    assert kit.do("integration-check")["tasks"] == {"D": "merged-and-checked"}
    kit.build("C", code("c", 3))

    place = Path(kit.do("status")["integration"]["path"])
    proof = {"source_path": "c.py", "asserted_line": "    return 3", "test_cmd": shlex.join([*PYTEST["command"], "test_c.py"])}
    write(place / ".kata" / "specs.json", json.dumps([proof]))
    assert kit.do("check", "--level", "mutation", "--select", place / ".kata" / "specs.json")["files"] == [".kata/mutation.json"]
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.do("save", "--name", "RESULT.json", "--from", place / ".kata" / "RESULT.json")
    done = kit.close_out()

    assert kit.merges() == ["A", "B", "D", "C"]
    branches = {one["name"]: one["merged"] for one in done["branches"]}
    assert branches == {f"kata/{kit.run_id}/{name}": True for name in ("integration", "task/A", "task/B", "task/C", "task/D")}
    log = [(line["op"], line["args"].get("task")) for line in kit.log() if line["exit"] == 0]
    order = [log.index(one) for one in (("task-start", "A"), ("task-start", "D"), ("task-commit", "A"), ("integrate", "A"), ("task-start", "B"),
                                        ("task-commit", "B"), ("task-commit", "D"), ("integrate", "B"), ("task-start", "C"), ("task-commit", "C"))]
    assert order == sorted(order), log
    assert json.loads((kit.dir / "RESULT.json").read_text(encoding="utf-8"))["passed"] == 5
    assert all(call[0] in ("sandbox", "--version") for call in codex_calls(kit.fake))


@pytest.mark.parametrize("contract", [False, True], ids=["everything committed", "contract not yet"])
def test_l17_a_plan_that_the_starting_commit_holds_already_is_frozen(conduct, contract):
    kit = conduct(tasks={"A": owning("a")})
    plain_git(kit.repo, "add", "--", PLAN_PATH)
    plain_git(kit.repo, "commit", "-q", "-m", "docs: plan")
    kit.head = plain_git(kit.repo, "rev-parse", "HEAD")
    if contract:
        write(kit.repo / "contracts" / "money" / "money.md", "# Money\n")
    kit.open()
    answer = kit.ask("start-checks", "--plan", PLAN_PATH)
    assert answer.exit == 0 and answer.json["data"]["plan"]["commit"] == kit.head, answer.text
    assert any("already committed" in note for note in answer.json["notes"])
    said = kit.do("status")
    assert "krun task-start --task A" in said["tasks"]["A"]["next"] and not any("freeze commit" in step for step in said["next"])
    refusal = kit.refused("commit", "--kind", "freeze", "--from-main", PLAN_PATH, "--message", FREEZE, code="nothing-staged")
    assert "needs no freeze commit" in refusal["message"]
    if contract:
        kit.do("commit", "--kind", "freeze", "--from-main", "contracts/money/money.md", "--message", "docs: contract")
    kit.build("A", code("a", 1))
    assert kit.evaluate().json["data"]["verdict"] == "PASS"


def test_l24_a_planned_task_that_was_not_built_is_no_pass_and_no_silent_end(conduct):
    kit = conduct(tasks={"A": owning("a"), "B": owning("b")})
    kit.open()
    kit.do("start-checks", "--plan", PLAN_PATH)
    kit.freeze()
    kit.build("A", code("a", 1))
    said = kit.evaluate()
    assert (said.exit, said.json["data"]["verdict"]) == (1, "NEEDS_WORK")
    assert said.json["data"]["reasons"] == ["planned, but not merged and checked: B (not-started)"]
    ended = kit.ask("close")
    assert ended.exit == 0 and any("B (not-started)" in note for note in ended.json["notes"])


# --------------------------------------------------------------------------- #
# A command that is killed, and the step texts of ``status`` and ``resume`` afterwards (A4.1)
# --------------------------------------------------------------------------- #

#: One operation in a process of its own that is killed at a fault point. Nothing of it runs afterwards, neither an ``except`` nor the log.
KILLED = """
import json, os, signal, sys
given = json.loads(sys.argv[1])
sys.path[:0] = given["path"]
from pathlib import Path
import krun, krun_env, krun_process, krun_testkit
me = krun_process.Entry(os.getpid(), 1, krun_process.datetime.now(krun_process.UTC), "python", "/")
krun_process.can_inspect, krun_process.list_processes = lambda: True, lambda: [me]
left = [given["at"]]
def fault(point):
    left[0] -= 1
    if left[0] == 0:
        os.kill(os.getpid(), signal.SIGKILL)
real, places = krun_env.DEFAULT_DEPS, {name: Path(given[name]) for name in ("install_root", "home")}
krun.main(given["argv"], krun_testkit.make_deps(environ=given["environ"], fault=fault, token=real.token, now=real.now, **places))
"""
COMMAND = re.compile(r"`krun ([^`]+)`")
FREEZE = "docs: freeze the plan"
SMALL = {".gitignore": IGNORE, "a.txt": "a\n", "b.txt": "b\n"}
WORK = {"A": {"a.txt": "worked on\n"}, "B": {"b.txt": "worked on\n"}}


class Literal(Conductor):
    """A conductor who knows nothing by heart: it does what the texts of ``status`` and ``resume`` say, word for word.

    It fills in only what a text leaves open. ``workers`` are the paths that ``task-start`` returned, so it knows whether a worker was ever
    started; one that was killed never answered. ``ended`` are the steps of the end for which it had an answer.
    """

    def __init__(self, *args: object, **options: object) -> None:
        super().__init__(*args, **options)
        self.workers: list[str] = []
        self.ended: list[str] = []
        self.steps: list[str] = []

    def kill(self, op: str, *argv: object, at: int) -> None:
        """The operation is killed at its fault point number ``at``."""
        whole = [op, *(str(part) for part in argv)] if op == "begin" else [op, "--repo", str(self.repo), "--run", self.run_id, *map(str, argv)]
        given = {"path": [path for path in sys.path if path], "argv": whole, "at": at, "environ": dict(self.deps.environ),
                 "install_root": str(self.deps.install_root), "home": str(self.deps.home)}
        done = subprocess.run([sys.executable, "-B", "-c", KILLED, json.dumps(given)], capture_output=True, text=True, check=False)
        assert (done.returncode, done.stdout) == (-9, ""), done.stderr

    def new_chat(self) -> None:
        """Another session goes on. It has only the repository, and no worker."""
        self.deps = self.environ(**{krun_kit.SESSIONS[self.host]: SECOND})
        self.workers.clear()
        self.ended.clear()

    def follow(self, until: Callable[[dict], bool]) -> None:
        """Do what ``status`` says, step by step, until ``until`` holds for its answer."""
        self.steps.clear()
        for _ in range(40):
            state = self.do("status")
            if until(state):
                return
            assert self.steps[-2:-1] != self.steps[-1:] or not self.steps, self.told("the same step again and again")
            assert state["open"], self.told("the run is closed, but not at the expected place")
            if state["next"]:
                self.obey(state["next"][0], None)
                continue
            texts = [(one["next"], task) for task, one in state["tasks"].items() if COMMAND.search(one["next"])]
            assert texts, self.told(f"no step says what to do: {state}")
            self.obey(*texts[0], path=state["tasks"][texts[0][1]]["path"])
        raise AssertionError(self.told("the steps lead nowhere"))

    def told(self, what: str) -> str:
        return "\n".join([what, *self.steps])

    def obey(self, text: str, task: str | None, path: str | None = None) -> None:
        """Run the first command of a step text."""
        if text.startswith("Every task is merged and checked"):
            self.end(text)
            return
        if "or if none was started, run" in text and path not in self.workers:
            text = text.partition("or if none was started, run")[2]
        elif task and "When the worker has reported" in text:
            self.work({"path": path}, WORK[task])
        op, *argv = shlex.split(COMMAND.search(text)[1])
        argv = [part for name, value in self.pairs(argv) for part in self.fill(op, task, name, value)]
        answer = self.ask(op, *argv)
        self.steps.append(f"{text}\n    -> krun {op} {shlex.join(argv)}: exit {answer.exit} {answer.code or ''}")
        if answer.code == "hook-not-passed":
            for hook in answer.json["question"]["items"]:
                self.do("choice", "--kind", "skip-hook", "--name", hook, "--scope", "run", "--answer", YES)
        elif answer.code == "no-evaluation-check":
            self.do("check", "--level", "evaluation", "--fingerprint", argv[argv.index("--fingerprint") + 1])
        else:
            assert answer.exit == 0, self.told(answer.text)
        if op == "task-start":
            self.workers.append(answer.json["data"]["path"])
        if op == "verdict" and answer.exit == 0:
            self.ended.append("verdict")

    @staticmethod
    def pairs(argv: list[str]) -> list[tuple[str, str | None]]:
        """Each option with its value, or with None."""
        found: list[tuple[str, str | None]] = []
        for part in argv:
            if part.startswith("--"):
                found.append((part, None))
            else:
                found[-1] = (found[-1][0], part)
        return found

    def fill(self, op: str, task: str | None, option: str, value: str | None) -> list[str]:
        """What a conductor writes for a ``<placeholder>``. A command that lacks an option does not get it here."""
        if value is None:
            return [option]
        if not (value.startswith("<") or "|" in value):
            return [option, value]
        if option in ("--file", "--from-main"):
            return [part for name in (WORK[task] if task else [PLAN_PATH]) for part in (option, name)]
        known = {"--message": FREEZE if op == "commit" else f"feat: {task}", "--answer": YES, "--operator-confirms": YES, "--evaluator": "PASS",
                 "--worker-replied": "yes", "--plan": PLAN_PATH}
        return [option, known[option]]

    def end(self, text: str) -> None:
        """The end as the text lists it: evaluation, closeout commit, ``sweep`` and ``close``. One step at a time."""
        if "Go on with the evaluation" in text and "verdict" not in self.ended:
            assert self.evaluate().json["data"]["verdict"] == "PASS"
            self.ended.append("verdict")
        elif "closeout" not in self.ended:
            answer = self.ask(*self.closeout())
            # A killed one was finished, or taken over by ``resume``. Then there is nothing new to commit.
            assert answer.exit == 0 or answer.code == "nothing-staged", answer.text
            self.ended.append("closeout")
        elif "sweep" not in self.ended:
            self.do("sweep")
            self.ended.append("sweep")
        else:
            self.do("close")

    def closeout(self) -> list[str]:
        report = f".planning/specs/{self.run_id}/CLOSEOUT.md"
        write(Path(self.do("status")["integration"]["path"]) / report, "# Closeout\n")
        return ["commit", "--kind", "closeout", "--file", report, "--message", "docs: closeout"]


class Step(NamedTuple):
    """One operation of the walk, with the state before it and what ``status`` says after it."""

    argv: list[str]
    points: list[str]  # the fault points that it passes, in order
    states: list[str]  # for each of them, what lay on the disk
    after: dict  # what ``status`` says when the step is done


class Shelf:
    """States of the whole folder, put aside under a name. They come back to the same place, so no path in them changes."""

    def __init__(self, ground: Path) -> None:
        self.here, self.saved = ground / "run", ground / "saved"
        self.kits: dict[str, dict] = {}

    def put(self, name: str, kit: Conductor) -> None:
        shutil.copytree(self.here, self.saved / name, symlinks=True)
        self.kits[name] = copy.deepcopy({key: value for key, value in vars(kit).items() if key not in ("capsys", "deps")}) | {"deps": kit.deps}

    def take(self, name: str, capsys) -> Conductor:
        """The conductor as it was then, and nothing of what happened since."""
        kit = object.__new__(Literal)
        vars(kit).update(copy.deepcopy({key: value for key, value in self.kits[name].items() if key != "deps"}), deps=self.kits[name]["deps"], capsys=capsys)
        shutil.rmtree(self.here, ignore_errors=True)
        shutil.rmtree(kit.deps.install_root / "checks", ignore_errors=True)
        shutil.copytree(self.saved / name, self.here, symlinks=True)
        return kit


class Walk(Shelf):
    """A run of two tasks, B after A, with every state before a step of it that a kill can hit. A is merged and checked before B starts."""

    def __init__(self, ground: Path) -> None:
        super().__init__(ground)
        self.steps: dict[str, Step] = {}

    def state(self, kit: Literal) -> str:
        """Everything that a later call can find: Kata's records, Git's references and worktrees, and which folders exist."""
        seen = hashlib.sha256()
        places = [kit.common / name for name in ("kata", "refs", "worktrees", "hooks")]
        for top in (*places, kit.deps.install_root / "checks", kit.repo / ".kata"):
            for path in sorted(top.rglob("*")):
                seen.update(f"{path}\0".encode())
                if path.is_file() and path.name not in ("mutex", "index"):
                    seen.update(path.read_bytes())
        return seen.hexdigest()

    def record(self, kit: Literal) -> None:
        def step(name: str, *argv: object, exit: int = 0) -> dict:
            self.put(name, kit)
            points: list[str] = []
            states: list[str] = []
            kit.deps = replace(kit.deps, fault=lambda point: (points.append(point), states.append(self.state(kit))))
            answer = kit.begin() if name == "begin" else kit.ask(*argv)
            assert answer.exit == exit, (name, answer.text)
            kit.deps = replace(kit.deps, fault=krun_env.DEFAULT_DEPS.fault)
            self.steps[name] = Step([str(part) for part in argv], points, states, kit.do("status"))
            return answer.json["question"] or answer.json["data"]

        def built(task: str) -> list[str]:
            return [part for name in WORK[task] for part in ("--file", name)] + ["--message", f"feat: {task}"]

        step("begin", "begin", *kit.options())
        [hook] = step("start-checks", "start-checks", "--plan", PLAN_PATH, exit=3)["items"]
        step("choice", "choice", "--kind", "skip-hook", "--name", hook, "--scope", "run", "--answer", YES)
        step("start-checks again", "start-checks", "--plan", PLAN_PATH)
        step("freeze", "commit", "--kind", "freeze", "--from-main", PLAN_PATH, "--message", FREEZE)
        kit.build("A", WORK["A"])
        brief = step("start", "task-start", "--task", "B")
        kit.workers.append(brief["path"])
        kit.work(brief, WORK["B"])
        step("stopped", "task-stopped", "--task", "B")
        step("commit", "task-commit", "--task", "B", *built("B"))
        step("integrate", "integrate", "--task", "B")
        step("check", "integration-check")
        number = step("evaluator", "fingerprint", "--role", "evaluator")["fingerprint"]
        step("evaluation", "check", "--level", "evaluation", "--fingerprint", number)
        step("verdict", "verdict", "--fingerprint", number, "--evaluator", "PASS")
        kit.ended.append("verdict")
        step("closeout", *kit.closeout())
        kit.ended.append("closeout")
        step("sweep", "sweep")
        kit.ended.append("sweep")
        step("close", "close")


_walk: list[Walk] = []


@pytest.fixture
def walk(ground, installed, capsys) -> Iterator[Walk]:
    if not _walk:
        clear(ground, installed)
        kit = Literal(ground / "run", installed, capsys, files=SMALL, config={"mode": "essential", "target": {"baselineGate": "true"}},
                      tasks={"A": ["a.txt"], "B": {"ownership": ["b.txt"], "depends_on": ["A"]}})
        write(kit.common / "hooks" / "pre-commit", "#!/bin/sh\nexit 1\n", 0o755)
        made = Walk(ground)
        made.record(kit)
        _walk.append(made)
    yield _walk[0]


@pytest.fixture(scope="module", autouse=True)
def forget_walk():
    yield
    _walk.clear()


def stops(step: Step, *, every: bool) -> list[int]:
    """The points to stop at: one for each different state on the disk, by its own name where it has one. Or only the first of each name."""
    last = {state: at for at, state in enumerate(step.states, 1)}
    if every:
        return sorted(last.values())
    return sorted({step.points[at - 1]: at for at in sorted(last.values(), reverse=True)}.values())


def as_after(expected: dict) -> Callable[[dict], bool]:
    """True for a state from which the run goes on as it did without the kill. Only a task's attempt and path may be other ones."""
    def plain(state: dict) -> list:
        text = re.sub(r"-attempt\d+", "", json.dumps([state["next"], {task: [one["state"], one["next"]] for task, one in state["tasks"].items()}]))
        return [state["open"], state["integration"]["check"], text]
    return lambda state: plain(state) == plain(expected)


def go_on(kit: Literal, until: Callable[[dict], bool]) -> None:
    """After a kill: find the run as a conductor finds it, and follow the texts. Without a run there is nothing to follow, so begin."""
    if not kit.run_known:
        for _ in range(2):
            seen = kit.main("preflight", "--repo", kit.repo, "--host", kit.host).json["data"]["openRuns"]
            if not seen:
                assert kit.begin().exit == 0
                break
            kit.run_id = seen[0]["runId"]
            kit.follow(lambda state: not state["open"] or until(state))
            if kit.do("status")["open"]:
                break
    kit.follow(until)


#: Steps that move the integration branch. They are stopped in every state that they leave, the others once at each kind of point.
CAREFUL = ("freeze", "integrate", "closeout")
STEPS = ("begin", "start-checks", "choice", "start-checks again", "freeze", "start", "stopped", "commit", "integrate", "check", "evaluator", "evaluation",
         "verdict", "closeout", "sweep", "close")


def finished(state: dict) -> bool:
    return not state["open"]


def has_verdict(kit: Literal) -> Callable[[dict], bool]:
    return lambda state: "verdict" in kit.ended


@pytest.mark.parametrize("name", STEPS)
def test_a4_1_a_kill_in_any_step_and_the_texts_lead_on(walk, capsys, name):
    """After every second kill another session goes on. The texts lead to the state that the step has without a kill. The last steps, and one kill
    in the start and in the merge of a task, are followed to the closed run, and a killed evaluation to its verdict."""
    step, wrong, number = walk.steps[name], [], STEPS.index(name)
    for turn, at in enumerate(stops(step, every=name in CAREFUL)):
        kit = walk.take(name, capsys)
        kit.run_known = name != "begin"
        kit.kill(*step.argv, at=at)
        if turn % 2:
            kit.new_chat()
        until = as_after(step.after)
        if name in ("closeout", "sweep", "close") or (turn == 0 and name in ("start", "integrate")):
            until = finished
        elif name == "evaluation":
            until = has_verdict(kit)
        try:
            go_on(kit, until)
            if until is finished:
                kit.clean()
            assert "begin again" not in kit.told(""), kit.told("a run that had passed is to be done again")
            merged = {"A": number > STEPS.index("freeze"), "B": number >= STEPS.index("integrate") or until is finished}
            assert kit.merges() == [task for task, there in merged.items() if there]
        except AssertionError as error:
            wrong.append(f"killed at {at}, {step.points[at - 1]}{', another session' if turn % 2 else ''}: {str(error)[:1500]}")
    assert not wrong, "\n\n".join(wrong)


def test_a4_1_every_fault_point_is_among_the_stops(walk):
    hit = {step.points[at - 1] for name, step in walk.steps.items() for at in stops(step, every=name in CAREFUL)}
    assert hit == set(krun_env.FAULT_POINTS)


@pytest.mark.parametrize("name", ["freeze", "commit", "closeout"])
def test_a4_1_a_session_ends_between_two_commands_and_another_one_finishes(walk, capsys, name):
    """Nothing was interrupted. The new session knows only the texts, and has to come from there to the closed run.

    Before ``commit`` the work is unfinished, so it stays in its worktree and B starts again. Before ``closeout`` the report is written and the
    verdict is given.
    """
    kit = walk.take(name, capsys)
    kit.new_chat()
    kit.follow(finished)
    assert kit.merges() == ["A", "B"]
    kit.clean(worktrees=1 if name == "commit" else 0)


def test_a4_1_a_merge_that_git_left_half_done(walk, capsys):
    """Killed as the merge starts, and Git got as far as the files. ``resume`` says what to do, and the task is merged once."""
    kit = walk.take("integrate", capsys)
    kit.kill(*walk.steps["integrate"].argv, at=1)
    plain_git(Path(kit.do("status")["integration"]["path"]), "merge", "--no-commit", "--no-ff", f"kata/{kit.run_id}/task/B")
    kit.follow(as_after(walk.steps["integrate"].after))
    assert kit.merges() == ["A", "B"]


# --------------------------------------------------------------------------- #
# What goes wrong in a run, and how it goes on
# --------------------------------------------------------------------------- #

QUICK = {"mode": "essential", "target": {"baselineGate": "true"}}


def started(kit: Conductor, *more: str, **options: object) -> Path:
    """A frozen run. Returns the integration worktree, as ``begin`` names it."""
    data = kit.open(**options)
    kit.do("start-checks", "--plan", PLAN_PATH)
    kit.freeze(*more)
    return Path(data["integration"]["path"])


def test_l12_a_failed_integration_check_is_repaired_and_a_judge_who_writes_is_undone(conduct):
    """Each task is right by itself and the two are wrong together, which only the integration check can see."""
    plus = {"plus.py": "from base import base\n\n\ndef plus():\n    return base() + 1\n",
            "test_plus.py": "from plus import plus\n\n\ndef test_plus():\n    assert plus() == 2\n"}
    kit = conduct(tasks={"A": owning("base"), "B": owning("plus")})
    place = started(kit)
    first, second = kit.do("task-start", "--task", "A"), kit.do("task-start", "--task", "B")
    kit.finish(first, kit.work(first, code("base", 5)))
    kit.finish(second, kit.work(second, plus))
    kit.do("integrate", "--task", "A")
    assert kit.do("integration-check")["tasks"] == {"A": "merged-and-checked"}
    kit.do("integrate", "--task", "B")
    failed = kit.failed("integration-check")
    assert failed["tasks"] == {"B": "merged-check-failed"}
    [why] = failed["result"]["reasons"]
    assert why.startswith("test_plus.py::test_plus fails")

    repair = kit.do("task-start", "--task", "B", "--repair", why)
    assert repair["repair"]["reason"] == why and (Path(repair["path"]) / "base.py").read_text(encoding="utf-8").endswith("return 5\n")
    kit.finish(repair, kit.work(repair, {"test_plus.py": plus["test_plus.py"].replace("== 2", "== 6")}))
    kit.do("integrate", "--task", "B")
    # The check looks at the commit. What somebody leaves in the integration worktree has no part in it, and is saved and taken away.
    write(place / "test_left.py", "def test_left():\n    assert False\n")
    assert kit.do("integration-check")["tasks"] == {"B": "merged-and-checked"}
    assert kit.refused("fingerprint", "--role", "evaluator", code="integration-not-clean")["items"] == ["test_left.py"]
    assert kit.do("restore-integration")["files"] == ["test_left.py"] and not (place / "test_left.py").exists()

    number = kit.do("fingerprint", "--role", "evaluator")["fingerprint"]
    kit.do("check", "--level", "evaluation", "--fingerprint", number)
    write(place / "base.py", "changed by the judge\n")
    void = kit.failed("verdict", "--fingerprint", number, "--evaluator", "PASS")
    assert void["verdict"] == "void" and void["then"] == "again"
    assert kit.do("restore-integration", "--fingerprint", number)["files"] == ["base.py"]
    assert (place / "base.py").read_text(encoding="utf-8").endswith("return 5\n")
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.close_out()
    assert kit.merges() == ["A", "B", "B"]


def test_l24_the_questions_of_the_start_are_answered_and_start_checks_is_repeated(conduct):
    """A red test, a question of the conductor, and another plan than the one that was looked at."""
    broken = {**FILES, "test_old.py": "def test_old():\n    assert 1 == 2\n"}
    kit = conduct(files=broken, tasks={"A": owning("a")})
    kit.open()
    own = kit.do("question", "--scope", "run", "--text", "Is the old test known?", "--option", "yes", "--option", "no")["question"]
    waiting = kit.refused("start-checks", "--plan", PLAN_PATH, code="question-open")
    assert waiting["items"] == [str(own["id"])]
    kit.do("answer", "--id", own["id"], "--answer", "yes, it is known")
    question = kit.asked("start-checks", "--plan", PLAN_PATH, code="starting-check-failed")
    assert question["items"] == ["test_old.py::test_old"] and "skip test_old.py::test_old" in question["options"]
    kit.do("choice", "--kind", "skip-test", "--name", question["items"][0], "--answer", "skip it, it is not ours")
    again = kit.do("start-checks", "--plan", PLAN_PATH)
    assert again["startingCheck"]["done"]
    kit.freeze()
    kit.build("A", code("a", 1))
    verdict = kit.evaluate().json["data"]
    assert verdict["verdict"] == "PASS" and verdict["notRun"] == ["test_old.py::test_old"]
    kit.close_out()


def test_l18_after_accept_inputs_the_run_commits_and_judges(conduct):
    """The operator edits an input, a setting of Git and an ordinary file. Each time the answer holds what the next command needs."""
    kit = conduct(files=SMALL, tasks={"A": ["a.txt"]}, config=QUICK)
    started(kit)
    brief = kit.do("task-start", "--task", "A")
    kit.do("task-stopped", "--task", "A")
    write(kit.repo / "INTENT.md", "# Another intent\n")
    files = kit.work(brief, WORK["A"])
    refusal = kit.refused("choice", "--kind", "accept-inputs", "--answer", YES, code="difference-changed")
    assert refusal["items"] == ["INTENT.md"]
    kit.do("choice", "--kind", "accept-inputs", "--shown", re.search(r"[0-9a-f]{64}", refusal["message"])[0], "--answer", YES)
    plain_git(kit.repo, "config", "filter.mine.clean", "./mine.sh")
    named = ("--task", "A", "--file", files[0], "--message", "feat: A")
    assert kit.refused("task-commit", *named, code="git-filter")["items"] == ["filter.mine.clean"]
    plain_git(kit.repo, "config", "--unset", "filter.mine.clean")
    write(kit.repo / "b.txt", "edited by the operator\n")
    kit.edited.append("b.txt")
    asked = kit.asked("task-commit", *named, code="main-changed")
    assert asked["items"] == ["b.txt"]
    kit.do("choice", "--kind", "accept-main-change", "--shown", re.search(r"[0-9a-f]{64}", asked["text"])[0], "--answer", YES)
    kit.commit_task(brief, files)
    kit.do("integrate", "--task", "A")
    kit.do("integration-check")
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.close_out()


def test_l2_and_l3_unattended_one_task_is_parked_and_the_other_goes_on(conduct):
    """A is parked twice: by a question of the conductor, and because the operator edited a file, which nobody can be asked about at once."""
    kit = conduct(files=SMALL, tasks={"A": ["a.txt"], "B": ["b.txt"]}, config=QUICK)
    started(kit, attended=None, unattended="")
    first, second = kit.do("task-start", "--task", "A"), kit.do("task-start", "--task", "B")
    assert kit.do("question", "--scope", "task", "--task", "A", "--text", "Which colour?", "--option", "red", "--option", "blue")["parked"] == "A"
    for brief in (first, second):
        kit.do("task-stopped", "--task", brief["task"])
    state = kit.do("status")
    assert {task: one["state"] for task, one in state["tasks"].items()} == {"A": "parked", "B": "unverified"}
    [question] = state["questions"]
    assert question["text"] == "Which colour?" and question["options"] == ["red", "blue"]
    kit.do("answer", "--id", question["id"], "--answer", "red")
    if kit.do("status")["tasks"]["A"]["state"] == "running":
        kit.do("task-stopped", "--task", "A")

    write(kit.repo / "a.txt", "edited by the operator\n")
    kit.edited.append("a.txt")
    files = kit.work(first, WORK["A"])
    kit.refused("task-commit", "--task", "A", "--file", *files, "--message", "feat: A", code="main-changed")
    kit.commit_task(second, kit.work(second, WORK["B"]))
    kit.do("integrate", "--task", "B")
    assert kit.do("integration-check")["tasks"] == {"B": "merged-and-checked"}
    state = kit.do("status")
    assert {task: one["state"] for task, one in state["tasks"].items()} == {"A": "parked", "B": "merged-and-checked"}
    [question] = state["questions"]
    assert question["task"] == "A" and "a.txt" in question["text"]
    # The operator made the change. So the conductor runs each command that the question names for this, and then answers.
    commands = re.findall(r"`choice (--kind \S+ --shown \S+)`", question["text"])
    named = [kit.ask("choice", *command.split(), "--answer", YES) for command in commands]
    kit.do("answer", "--id", question["id"], "--answer", YES)
    kit.commit_task(first, files)
    kit.do("integrate", "--task", "A")
    kit.do("integration-check")
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.close_out()
    assert kit.merges() == ["B", "A"]
    assert [answer.text for answer in named if answer.exit != 0] == [], "the question names a command that is refused"


def test_l24_needs_work_then_a_repair_and_a_second_evaluation(conduct):
    kit = conduct(files=SMALL, tasks={"A": ["a.txt"]}, config=QUICK)
    started(kit)
    kit.build("A", WORK["A"])
    first = kit.evaluate("NEEDS_WORK")
    assert first.exit == 1 and first.json["data"]["verdict"] == "NEEDS_WORK" and first.json["data"]["reasons"] == ["the evaluator says NEEDS_WORK"]
    brief = kit.build("A", {"a.txt": "better\n"}, "--repair", "the evaluator wants a better a.txt")
    assert brief["attempt"] == 2
    second = kit.evaluate().json["data"]
    assert second["verdict"] == "PASS" and second["tested"] != first.json["data"]["tested"] and second["fingerprint"] != first.json["data"]["fingerprint"]
    kit.close_out()
    assert kit.merges() == ["A", "A"] and kit.shown("a.txt").strip() == "better"


API = "contracts/api/index.py"
PRICES = ("def price(item: str) -> int: ...\n", "def price(item: str, tax: bool) -> int: ...\n")


def pin(folder: Path, text: str) -> str:
    write(folder / "index.py", text)
    return surface_hash(folder)


def building_on(value: str) -> dict:
    return {"A": {"ownership": ["a.txt"], "builds_against": [f"api@{value}"]}, "B": ["b.txt"]}


def contract_changes(kit: Conductor, place: Path) -> str:
    """The new contract and the plan with its new hash, in the integration worktree. Returns the message that says so."""
    value = pin(kit.top / "pin", PRICES[1])
    write(place / API, PRICES[1])
    write(place / PLAN_PATH, plan_text(building_on(value)))
    return f"feat: the price knows the tax\n\nKata-Supersede: api@{value}\nKata-Invalidated: A"


def test_l17_a_contract_commit_resets_the_task_that_builds_on_it(conduct):
    """A was merged and checked on the old contract. It starts again on the new one, and B is left alone."""
    kit = conduct(files={**SMALL, API: PRICES[0]}, tasks={}, config=QUICK)
    write(kit.repo / PLAN_PATH, plan_text(building_on(pin(kit.top / "pin", PRICES[0]))))
    place = started(kit)
    for task in ("A", "B"):
        kit.build(task, WORK[task])
    message = contract_changes(kit, place)
    done = kit.do("commit", "--kind", "contract", "--file", API, "--file", PLAN_PATH, "--message", message)
    assert done["invalidated"] == ["A"]
    states = {task: one["state"] for task, one in kit.do("status")["tasks"].items()}
    assert states["A"] == "not-started" and states["B"] in ("merged-and-checked", "merged-check-pending"), states
    brief = kit.build("A", {"a.txt": "with tax\n"})
    assert plain_git(kit.repo, "show", f"{brief['branch']}:{API}") == PRICES[1].strip() and brief["attempt"] == 2
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.close_out()
    assert kit.merges() == ["A", "B", "A"]


def reads_the_contract(name: str, tax: bool) -> dict[str, str]:
    """Work that fits only one version of the contract."""
    return {f"{name}.py": f"TAX = {tax}\n", f"test_{name}.py": f"from pathlib import Path\n\nfrom {name} import TAX\n\n\ndef test_{name}():\n"
            f"    assert ('tax' in Path('{API}').read_text()) is TAX\n"}


@pytest.mark.parametrize("rebuilt", ["before the check", "after the check"])
@pytest.mark.parametrize("y_after_x", [False, True])
def test_l17_the_old_work_on_a_contract_fails_the_check_until_every_task_is_built_again(conduct, rebuilt, y_after_x):
    """The old code of a reset task stays merged. So the check fails until the last one is there, and the steps have to lead to that."""
    if y_after_x and rebuilt == "before the check":
        pytest.skip("Y cannot start before X is merged")
    kit = conduct(files={**FILES, API: PRICES[0]}, tasks={})

    def tasks(value: str) -> dict:
        on = {"builds_against": [f"api@{value}"]}
        return {"X": owning("x", **on), "Y": owning("y", **on, depends_on=["X"] if y_after_x else []), "Z": owning("z")}

    write(kit.repo / PLAN_PATH, plan_text(tasks(pin(kit.top / "pin", PRICES[0]))))
    place = started(kit)
    for name in ("x", "y"):
        kit.build(name.upper(), reads_the_contract(name, False))
    value = pin(kit.top / "pin", PRICES[1])
    write(place / API, PRICES[1])
    write(place / PLAN_PATH, plan_text(tasks(value)))
    kit.do("commit", "--kind", "contract", "--file", API, "--file", PLAN_PATH, "--message",
           f"feat: tax\n\nKata-Supersede: api@{value}\nKata-Invalidated: X\nKata-Invalidated: Y")

    def rebuild(name: str) -> dict:
        assert f"krun task-start --task {name.upper()}`" in kit.do("status")["tasks"][name.upper()]["next"]
        brief = kit.do("task-start", "--task", name.upper())
        kit.finish(brief, kit.work(brief, {f"{name}.py": "TAX = True\n"}))
        return brief

    if rebuilt == "before the check":
        rebuild("x"), rebuild("y")
        kit.do("integrate", "--task", "X")
    else:  # another task is merged first, and its check fails because of the old work
        brief = kit.do("task-start", "--task", "Z")
        kit.finish(brief, kit.work(brief, code("z", 1)))
        kit.do("integrate", "--task", "Z")
        assert kit.failed("integration-check")["tasks"] == {"Z": "merged-check-failed"}
        rebuild("x")
        kit.do("integrate", "--task", "X")
    kit.failed("integration-check")  # Y still has its old work
    if rebuilt == "after the check":
        rebuild("y")
    assert "krun integrate --task Y" in kit.do("status")["tasks"]["Y"]["next"]
    kit.do("integrate", "--task", "Y")
    kit.do("integration-check")
    if rebuilt == "before the check":
        kit.build("Z", code("z", 1))
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kit.close_out()


def test_l6_close_incomplete_then_resume_in_another_session(conduct):
    """One task is committed and one is unfinished. The other session finishes both."""
    kit = conduct(files=SMALL, tasks={"A": ["a.txt"], "B": ["b.txt"]}, config=QUICK)
    started(kit)
    first, second = kit.do("task-start", "--task", "A"), kit.do("task-start", "--task", "B")
    kit.finish(first, kit.work(first, WORK["A"]))
    kit.work(second, {"b.txt": "half of it\n"})
    kit.do("task-stopped", "--task", "B")
    kept = kit.do("close", "--incomplete")
    assert kept["lock"] == "kept" and Path(second["path"]).exists()

    kit.deps = kit.environ(CODEX_THREAD_ID=SECOND)
    [found] = kit.main("preflight", "--repo", kit.repo, "--host", kit.host).json["data"]["openRuns"]
    assert found["runId"] == kit.run_id
    asked = kit.asked("resume", code="confirm-resume")
    data = kit.do("resume", "--operator-confirms", asked["options"][0])
    assert data["session"] == "new" and data["problems"] == []
    assert {task: one["state"] for task, one in data["tasks"].items()} == {"A": "committed", "B": "unverified"}
    kit.do("integrate", "--task", "A")
    kit.do("integration-check")
    # The worker of the earlier session cannot go on. A new attempt starts from the integration commit; the old work stays in its worktree.
    again = kit.do("task-start", "--task", "B", "--retry")
    assert again["attempt"] == 2 and again["path"] != second["path"]
    kit.finish(again, kit.work(again, {"b.txt": "all of it\n"}))
    kit.do("integrate", "--task", "B")
    kit.do("integration-check")
    assert kit.evaluate().json["data"]["verdict"] == "PASS"
    kept = kit.do("sweep")["kept"]
    assert second["path"] in [one["name"] for one in kept]  # the unfinished work of the first attempt is not thrown away
    kit.close_out(kept=1)
    assert kit.merges() == ["A", "B"]


# --------------------------------------------------------------------------- #
# A Claude host without Codex workers (BC-13, C-B1), and the same counts on both ways (A11.7)
# --------------------------------------------------------------------------- #


class Claude(Conductor):
    """Checks with ``gate_emit`` and commits with ordinary Git, as a Claude conductor does today, and tells ``krun`` afterwards."""

    def __init__(self, *args: object, **options: object) -> None:
        super().__init__(*args, host="claude", **options)

    def gate(self, place: Path, level: str, *more: object, out: str = ".kata") -> Answer:
        """``gate_emit`` in that worktree, then ``record-check``."""
        head = plain_git(place, "rev-parse", "HEAD")
        done = subprocess.run([sys.executable, "-B", str(GATE), "--gate-name", level, "--footprint", ".", "--baseline", self.head, "--result", head,
                               "--out", out, "--runners", str(self.repo / "kata.config")], cwd=place, capture_output=True, text=True, check=False)
        assert (place / out / "RESULT.json").exists(), done.stderr
        return self.ask("record-check", "--level", level, "--result", place / out / "RESULT.json", *more)

    def commit(self, place: Path, kind: str, files: Iterable[str], message: str, *lines: str) -> dict:
        """An ordinary commit with Kata's lines, then ``record-commit``."""
        plain_git(place, "add", "--", *files)
        plain_git(place, "commit", "-q", "-m", message, "-m", "\n".join([f"Kata-Run: {self.run_id}", f"Kata-Kind: {kind}", *lines]))
        return self.do("record-commit", "--kind", kind, "--commit", plain_git(place, "rev-parse", "HEAD"))

    def build(self, task: str, files: Mapping[str, str], *more: object) -> dict:
        brief = self.do("task-start", "--task", task, *more)
        assert brief["worker"] == "claude-native"
        place = Path(brief["path"])
        names = self.work(brief, files)
        plain_git(place, "add", "--", *names)
        plain_git(place, "commit", "-q", "-m", f"feat: {task}", "-m", f"Kata-Run: {self.run_id}\nKata-Kind: task\nKata-Attempt: {task}#{brief['attempt']}")
        assert self.do("task-stopped", "--task", task, "--host-confirmed")["settled"] is True
        assert self.gate(place, "task", "--task", task).json["data"]["tasks"] == {task: "verified-uncommitted"}
        self.do("record-commit", "--kind", "task", "--task", task, "--commit", plain_git(place, "rev-parse", "HEAD"))
        self.do("integrate", "--task", task)
        passed = self.gate(Path(self.do("status")["integration"]["path"]), "integration")
        assert passed.exit == 0 and passed.json["data"]["tasks"][task] == "merged-and-checked", passed.text
        return brief


def test_l21_a_result_for_an_older_commit_of_a_task_does_not_count(ground, installed, capsys):
    clear(ground, installed)
    kit = Claude(ground / "run", installed, capsys, tasks={"A": owning("a")})
    place = Path(kit.open()["integration"]["path"])
    kit.do("start-checks", "--plan", PLAN_PATH)
    write(place / PLAN_PATH, (kit.repo / PLAN_PATH).read_text(encoding="utf-8"))
    kit.commit(place, "freeze", [PLAN_PATH], FREEZE)
    brief = kit.do("task-start", "--task", "A")
    work = Path(brief["path"])

    def commit(files: dict) -> None:
        plain_git(work, "add", "--", *kit.work(brief, files))
        plain_git(work, "commit", "-q", "-m", "feat: A", "-m", f"Kata-Run: {kit.run_id}\nKata-Kind: task\nKata-Attempt: A#1")

    commit(code("a", 1))
    kit.do("task-stopped", "--task", "A", "--host-confirmed")
    assert kit.gate(work, "task", "--task", "A").exit == 0
    commit({"a.py": "def a():\n    return 9\n"})
    kit.refused("record-check", "--level", "task", "--task", "A", "--result", work / ".kata" / "RESULT.json", code="other-commit")


def test_c_b1_and_bc_13_a_claude_run_without_codex_walks_every_step(ground, installed, capsys):
    """The walk of PLAN section 6. Ordinary Git and ``gate_emit`` do the work, ``krun`` keeps the record."""
    clear(ground, installed)
    tasks = {"A": {**owning("a"), "builds_against": [f"api@{pin(ground / 'pin', PRICES[0])}"]}, "B": owning("b", depends_on=["A"])}
    kit = Claude(ground / "run", installed, capsys, files={**FILES, API: PRICES[0]}, tasks=tasks)
    place = Path(kit.open(worktree_root=str(ground / "run" / "trees"))["integration"]["path"])
    assert place.is_relative_to(ground / "run" / "trees")
    kit.do("start-checks", "--plan", PLAN_PATH)
    write(place / PLAN_PATH, (kit.repo / PLAN_PATH).read_text(encoding="utf-8"))
    kit.commit(place, "freeze", [PLAN_PATH], FREEZE)
    kit.build("A", code("a", 1))
    kit.build("B", code("b", 2))

    value = pin(ground / "pin", PRICES[1])
    write(place / API, PRICES[1])
    write(place / PLAN_PATH, plan_text({**tasks, "A": {**tasks["A"], "builds_against": [f"api@{value}"]}}))
    changed = kit.commit(place, "contract", [API, PLAN_PATH], "feat: the price knows the tax", f"Kata-Supersede: api@{value}", "Kata-Invalidated: A")
    assert changed["invalidated"] == ["A"]
    kit.build("A", code("a", 3))

    # An interruption: another session finds the run and goes on.
    kit.deps = kit.environ(CLAUDE_CODE_SESSION_ID=SECOND)
    seen = kit.do("status")
    assert seen["thisSession"] is False and "krun resume --operator-confirms" in seen["next"][0]
    assert kit.do("resume", "--operator-confirms", YES)["problems"] == []

    copies = Path(kit.do("register-copy", "--purpose", "mutation")["path"])
    shutil.copytree(place, copies / "proof", ignore=shutil.ignore_patterns(".git", ".kata"))
    test = [*PYTEST["command"], "test_a.py"]
    assert subprocess.run(test, cwd=copies / "proof", capture_output=True, check=False).returncode == 0
    write(copies / "proof" / "a.py", "def a():\n    return 0\n")
    assert subprocess.run(test, cwd=copies / "proof", capture_output=True, check=False).returncode == 1
    write(place / ".kata" / "mutation.json", json.dumps({"records": [{"testWentRed": True, "nonVacuous": True}], "allNonVacuous": True}))
    kit.do("record-check", "--level", "mutation", "--result", place / ".kata" / "mutation.json")

    number = kit.do("fingerprint", "--role", "evaluator")["fingerprint"]
    assert kit.gate(place, "evaluation", "--fingerprint", number, out=".kata/reports/evaluation").exit == 0
    verdict = kit.do("verdict", "--fingerprint", number, "--evaluator", "PASS")
    assert verdict["verdict"] == "PASS"
    report = f".planning/specs/{kit.run_id}/CLOSEOUT.md"
    write(place / report, "# Closeout\n")
    kit.commit(place, "closeout", [report], "docs: closeout")
    kit.do("save", "--name", "RESULT.json", "--from", place / ".kata" / "RESULT.json")
    swept = kit.do("sweep")
    assert swept["unexplained"] == [] and not copies.exists()
    done = kit.do("close")
    assert done["lock"] == "released" and done["unexplained"] == [] and done["references"] == [], done
    kit.clean()

    record = kit.record
    assert {task: one["state"] for task, one in record["tasks"].items()} == {"A": "merged-and-checked", "B": "merged-and-checked"}
    assert [len(record["tasks"][task]["attempts"]) for task in ("A", "B")] == [2, 1] and record["plan"]["commit"] == changed["commit"]
    results = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((kit.dir / "results").glob("*.json"), key=lambda path: int(path.stem))]
    assert [one["level"] for one in results if one["level"] in ("task", "integration", "mutation", "evaluation")] == [
        *["task", "integration"] * 3, "mutation", "evaluation"] and {one["verdict"] for one in results} == {"PASS"}
    kinds = [line["args"]["kind"] for line in kit.log() if line["op"] == "record-commit" and line["exit"] == 0]
    assert kinds == ["freeze", "task", "task", "contract", "task", "closeout"]
    assert not any(line["op"] in ("task-commit", "commit", "integration-check", "check") for line in kit.log())
    assert not [call for call in codex_calls(kit.fake) if call[0] != "--version"], "no Codex sandbox and no Codex worker"


VITEST_PROJECT = os.environ.get("KATA_VITEST_PROJECT")
RED = "web/a.test.ts::cart > adds an item"  # the sample has one test that fails
COUNTS = ("passed", "failed", "skipped")


@pytest.mark.skipif(not VITEST_PROJECT, reason="KATA_VITEST_PROJECT is not set")
def test_a11_7_the_typescript_sample_gives_the_counts_of_gate_emit(conduct):
    """The sample is read, never written: its files are copied, and each of its packages is a link."""
    source = Path(VITEST_PROJECT)
    web = {"id": "web", "kind": "vitest", "command": ["node", "../node_modules/vitest/vitest.mjs", "run"], "cwd": "web"}
    files = {"package.json": (source / "package.json").read_text(encoding="utf-8"), ".gitignore": IGNORE + "node_modules/\n", "b.txt": "b\n"}
    files |= {f"web/{path.relative_to(source / 'web').as_posix()}": path.read_text(encoding="utf-8")
              for path in (source / "web").rglob("*") if path.is_file()}
    kit = conduct(files=files, tasks={"T1": ["b.txt"], "T2": {"ownership": ["web"], "fixes_tests": [RED]}},
                  config={"mode": "essential", "testRunners": [web]})
    (kit.repo / "node_modules").mkdir()
    for package in (source / "node_modules").iterdir():
        if not package.name.startswith("."):
            (kit.repo / "node_modules" / package.name).symlink_to(package, target_is_directory=True)
    place = Path(kit.open()["integration"]["path"])
    question = kit.asked("start-checks", "--plan", PLAN_PATH, code="starting-check-failed")
    assert question["items"] == [RED] and f"expect-fix {RED}" in question["options"]
    kit.do("choice", "--kind", "expect-fix", "--name", RED, "--answer", YES)
    kit.do("start-checks", "--plan", PLAN_PATH)
    kit.freeze()
    kit.build("T1", {"b.txt": "worked on\n"})
    assert kit.do("integration-check")["files"][0] == ".kata/RESULT.json"
    mine = json.loads((place / ".kata" / "RESULT.json").read_text(encoding="utf-8"))
    out = kit.top / "out"
    done = subprocess.run([sys.executable, "-B", str(GATE), "--gate-name", "integration", "--footprint", ".", "--baseline", kit.head, "--result",
                           plain_git(place, "rev-parse", "HEAD"), "--out", str(out), "--runners", str(kit.repo / "kata.config")],
                          cwd=place, capture_output=True, text=True, check=False)
    theirs = json.loads((out / "RESULT.json").read_text(encoding="utf-8"))
    assert [mine[name] for name in COUNTS] == [theirs[name] for name in COUNTS], done.stderr
    # ``krun`` starts the runner once more without the test that is expected to fail. The first start is that of ``gate_emit``.
    [whole, *_], [one] = mine["runners"], theirs["runners"]
    assert [whole[name] for name in ("id", *COUNTS)] == [one[name] for name in ("id", *COUNTS)]
    assert mine["passed"] > 1 and mine["failed"] == 1
