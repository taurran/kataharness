"""krun.py - the command that does a run's local Git work: worktrees, checks, commits, merges and cleanup.

It is started from Kata's installed copy only, as::

    <set>/venv/bin/python -I -S -B <set>/tools/krun.py <operation> --repo <main> --run <run-id> ...

It prints exactly one JSON object: ``op``, ``ok``, ``exit``, ``runId``, ``data``, ``refusal``, ``question``, ``notes``. Nothing of a project
is ever imported, and until every file of the copy is compared with its record only the standard library runs.

- ``guard`` is the one place that proves that Git can be written, vets Git's settings, and looks at the push block and the integration
  branch. ``main`` calls it before every operation that is not in ``READ_ONLY``.
- ``main`` runs the operation in ``krun_env.own_environment`` and writes the action log, also for a refused call.
- ``verify-install``, ``preflight`` and ``begin`` are here, and ``reclaim`` is in ``krun_reclaim``, because these four need no run. The other operations are the ``op_`` functions in ``OPERATIONS``.

There is no operation that publishes, fetches, moves a branch back or takes a Git command.

Contract: DESIGN L32, L30, L12, L25, L34, L10, L11, L15, L35.
"""
import sys

sys.dont_write_bytecode = True  # the installed copy must stay as recorded

if __name__ == "__main__" and not (sys.flags.isolated and sys.flags.no_site):
    # Before any import: without these options a file of the current folder, PYTHONPATH or a .pth file could be loaded in its place.
    print('{"op": null, "ok": false, "exit": 2, "runId": null, "data": {}, "refusal": {"code": "bad-start", "message": '
          '"krun.py is started as <set>/venv/bin/python -I -S -B <set>/tools/krun.py", "items": []}, "question": null, "notes": []}')
    sys.exit(2)

import argparse  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402
import traceback  # noqa: E402
from collections.abc import Mapping, Sequence  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from types import ModuleType, SimpleNamespace  # noqa: E402

ALTERED = 6
INTERNAL = 70


def _shape(op: str | None, exit: int, *, run_id: str | None = None, data: Mapping | None = None, refusal: Mapping | None = None,
           question: Mapping | None = None, notes: Sequence[str] = ()) -> dict:
    return {"op": op, "ok": exit == 0, "exit": exit, "runId": run_id, "data": dict(data or {}), "refusal": refusal, "question": question,
            "notes": list(notes)}


def _say(answer: dict) -> int:
    """The one line of output. ASCII only, so that every console can show it."""
    sys.stdout.write(json.dumps(answer, default=str) + "\n")
    sys.stdout.flush()
    return answer["exit"]


# --------------------------------------------------------------------------- #
# Before anything of Kata is imported (L30). Standard library only
# --------------------------------------------------------------------------- #

_MANIFEST = "kata-set.json"


def _digest(path: str) -> str:
    """As ``install_set`` records it: the hash of a file's bytes, or of a link's target. No link is followed."""
    if os.path.islink(path) or os.path.isjunction(path):
        return hashlib.sha256(b"link:" + os.fsencode(os.readlink(path))).hexdigest()
    if not stat.S_ISREG(os.lstat(path).st_mode):
        return "not a file"
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _differences(top: str) -> list[str]:
    """The names in the installed copy ``top`` that are not as recorded. Any doubt is a difference."""
    def fail(error: OSError) -> None:
        raise error

    try:
        with open(os.path.join(top, _MANIFEST), "rb") as file:
            data = file.read()
        record = json.loads(data)
        root = os.path.dirname(os.path.dirname(top))
        with open(os.path.join(root, "current.json"), "rb") as file:
            current = json.load(file).get(record["platform"]) or {}
        known, found = record["files"], {}
        for here, folders, names in os.walk(top, onerror=fail):
            links = [name for name in folders if os.path.islink(os.path.join(here, name)) or os.path.isjunction(os.path.join(here, name))]
            folders[:] = [name for name in folders if name not in links]
            for name in (*names, *links):
                path = os.path.join(here, name)
                found[os.path.relpath(path, top).replace(os.sep, "/")] = _digest(path)
        del found[_MANIFEST]
        # After a reinstall ``current.json`` names another copy, and this one can still finish its run.
        same = current.get("path") != top or current.get("manifestSha256") == hashlib.sha256(data).hexdigest()
        if not same or os.path.basename(top) != f"{record['platform']}-{record['commit']}":
            return [_MANIFEST]
        return sorted(name for name in {*known, *found} if known.get(name) != found.get(name))
    except OSError as error:
        return [str(error.filename)]
    except (ValueError, KeyError, TypeError, AttributeError):
        return [f"{_MANIFEST} or current.json, which cannot be read"]


def _reinstall(platform: str) -> str:
    return f"Run `sh install.sh --platform {platform}` in the Kata checkout (on Windows `install.ps1`), then try again"


def _start() -> int:
    """Compare this copy with its record, and only then import Kata from it and do the operation."""
    top = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    op = next((part for part in sys.argv[1:2] if not part.startswith("-")), None)
    try:
        platform = os.path.basename(top).partition("-")[0]
        again = _reinstall(platform if platform in ("claude", "codex") else "<claude or codex>")
        if os.path.basename(os.path.dirname(top)) != "sets":
            return _say(_shape(op, ALTERED, refusal={
                "code": "not-an-installed-copy", "message": f"{top} is not an installed copy of Kata, so nothing was run. {again}", "items": []}))
        if changed := _differences(top):
            shown = f"{', '.join(changed[:5])}{f' and {len(changed) - 5} more' if len(changed) > 5 else ''}"
            return _say(_shape(op, ALTERED, refusal={
                "code": "set-altered", "message": f"Kata's installed copy is not as it was installed, so nothing was run: {shown}. {again}", "items": changed}))
        packages = ("Lib",) if os.name == "nt" else ("lib", f"python{sys.version_info[0]}.{sys.version_info[1]}")
        sys.path += [os.path.join(top, "tools"), os.path.join(top, "venv", *packages, "site-packages")]
        import krun

        return krun.main()
    except BaseException as error:
        return _say(_shape(op, INTERNAL, refusal={
            "code": "internal-error", "message": f"Kata's installed copy could not be loaded: {type(error).__name__}", "items": []}))


if __name__ == "__main__":
    sys.exit(_start())

# --------------------------------------------------------------------------- #
# From here on this is the module ``krun``, which ``_start`` imports from the compared copy
# --------------------------------------------------------------------------- #

import codex_session  # noqa: E402
import disk_space  # noqa: E402
import install_set  # noqa: E402
import krun_checks  # noqa: E402
import krun_commit  # noqa: E402
import krun_env  # noqa: E402
import krun_fingerprint  # noqa: E402
import krun_git  # noqa: E402
import krun_hooks  # noqa: E402
import krun_packages  # noqa: E402
import krun_permission  # noqa: E402
import krun_pushblock  # noqa: E402
import krun_reclaim  # noqa: E402
import krun_record  # noqa: E402
import krun_resume  # noqa: E402
import krun_sandbox  # noqa: E402
import krun_start  # noqa: E402
import krun_sweep  # noqa: E402
import krun_worktree  # noqa: E402
import project_copy  # noqa: E402
from krun_env import DEFAULT_DEPS, Deps, OpResult, Question, Refusal  # noqa: E402
from krun_record import Run  # noqa: E402

# --------------------------------------------------------------------------- #
# The operations (L32)
# --------------------------------------------------------------------------- #

#: Each operation on a run, with the module and the name of its function.
OPERATIONS: dict[str, tuple[ModuleType, str]] = {
    "start-checks": (krun_start, "op_start_checks"),
    "commit": (krun_commit, "op_commit"),
    "choice": (krun_record, "op_choice"),
    "question": (krun_record, "op_question"),
    "answer": (krun_record, "op_answer"),
    "task-start": (krun_worktree, "op_task_start"),
    "task-stopped": (krun_worktree, "op_task_stopped"),
    "stop-check": (krun_worktree, "op_stop_check"),
    "task-commit": (krun_commit, "op_task_commit"),
    "integrate": (krun_worktree, "op_integrate"),
    "integration-check": (krun_checks, "op_integration_check"),
    "restore-integration": (krun_worktree, "op_restore_integration"),
    "check": (krun_checks, "op_check"),
    "fingerprint": (krun_fingerprint, "op_fingerprint"),
    "verdict": (krun_checks, "op_verdict"),
    "install-packages": (krun_packages, "op_install_packages"),
    "register-copy": (krun_sweep, "op_register_copy"),
    "record-commit": (krun_commit, "op_record_commit"),
    "record-check": (krun_checks, "op_record_check"),
    "save": (krun_record, "op_save"),
    "status": (krun_resume, "op_status"),
    "resume": (krun_resume, "op_resume"),
    "sweep": (krun_sweep, "op_sweep"),
    "close": (krun_sweep, "op_close"),
    "close-old": (krun_sweep, "op_close_old"),
}

#: The operations that change nothing in the project. ``guard`` runs before every other one, listed below or not.
READ_ONLY = ("verify-install", "preflight", "status")
GUARDED = (
    "begin", "start-checks", "commit", "choice", "question", "answer", "task-start", "task-stopped", "stop-check", "task-commit", "integrate",
    "integration-check", "restore-integration", "check", "fingerprint", "verdict", "install-packages", "register-copy", "record-commit",
    "record-check", "save", "resume", "sweep", "close", "close-old", "reclaim",
)
#: What still works after something else moved the integration branch (L12).
AFTER_MOVE = ("resume", "question", "answer", "save", "sweep", "close", "close-old", "record-commit")


class _Parser(argparse.ArgumentParser):
    """Refuses instead of printing a usage text and ending the process."""

    def __init__(self, **options: object) -> None:
        super().__init__(**{**options, "add_help": False, "allow_abbrev": False})

    def error(self, message: str) -> None:
        raise Refusal("bad-arguments", message)


def _parser() -> tuple[_Parser, dict[str, argparse.ArgumentParser]]:
    """The table of L32. Names of files, tasks and tests, and all texts, are data: the operations check them."""
    parser = _Parser(prog="krun")
    table = parser.add_subparsers(dest="op", metavar="<operation>", required=True)
    parsers: dict[str, argparse.ArgumentParser] = {}

    def operation(name: str, *, run: bool = True) -> argparse.ArgumentParser:
        parsers[name] = one = table.add_parser(name)
        one.add_argument("--repo", required=True)
        if run:
            one.add_argument("--run", required=True)
        return one

    def flag(one: argparse.ArgumentParser, *names: str) -> None:
        for name in names:
            one.add_argument(name, action="store_true")

    def several(one: argparse.ArgumentParser, name: str, *, required: bool = False) -> None:
        one.add_argument(name, action="extend", nargs="+", required=required)

    operation("verify-install", run=False).add_argument("--platform", required=True, choices=("claude", "codex"))
    operation("preflight", run=False).add_argument("--host", required=True, choices=krun_record.HOSTS)

    one = operation("begin", run=False)
    one.add_argument("--host", required=True, choices=krun_record.HOSTS)
    one.add_argument("--slug", required=True)
    one.add_argument("--start-commit", required=True)
    one.add_argument("--approval", required=True, choices=codex_session.WAYS)
    attended = one.add_mutually_exclusive_group(required=True)
    attended.add_argument("--attended", action="store_true", dest="attended", default=None)
    attended.add_argument("--unattended", action="store_false", dest="attended", default=None)
    one.add_argument("--goal-paused")
    one.add_argument("--push-block", required=True, choices=("yes", "no"))
    flag(one, "--codex-builds", "--add-ignore-line", "--ask-once")
    one.add_argument("--worktree-root")
    several(one, "--path")
    one.add_argument("--workers", type=int)
    one.add_argument("--max-tasks", type=int)
    one.add_argument("--max-hours", type=float)
    one.add_argument("--work", choices=krun_permission.WORK, default="code")
    one.add_argument("--shown")
    one.add_argument("--accept", action="append")

    one = operation("start-checks")
    one.add_argument("--plan", required=True)
    one.add_argument("--scan")

    one = operation("commit")
    one.add_argument("--kind", required=True)
    several(one, "--file")
    several(one, "--from-main")
    one.add_argument("--message", required=True)

    one = operation("choice")
    one.add_argument("--kind", required=True)
    for name in ("--name", "--scope", "--reason", "--shown"):
        one.add_argument(name)
    one.add_argument("--answer", required=True)

    one = operation("question")
    one.add_argument("--scope", required=True)
    one.add_argument("--task")
    one.add_argument("--text", required=True)
    several(one, "--option")

    one = operation("answer")
    one.add_argument("--id", required=True, type=int)
    one.add_argument("--answer", required=True)

    one = operation("task-start")
    one.add_argument("--task", required=True)
    flag(one, "--retry", "--continue")
    one.add_argument("--repair")
    one.add_argument("--worker")

    one = operation("task-stopped")
    one.add_argument("--task", required=True)
    flag(one, "--host-confirmed")

    one = operation("stop-check")
    one.add_argument("--task", required=True)
    one.add_argument("--worker-replied", choices=("yes", "no"))

    one = operation("task-commit")
    one.add_argument("--task", required=True)
    several(one, "--file", required=True)
    one.add_argument("--message", required=True)

    one = operation("integrate")
    one.add_argument("--task", required=True)

    operation("integration-check")

    operation("restore-integration").add_argument("--fingerprint", type=int)

    one = operation("check")
    one.add_argument("--level", required=True)
    one.add_argument("--fingerprint", type=int)
    several(one, "--select")

    one = operation("fingerprint")
    one.add_argument("--role")
    one.add_argument("--compare", type=int)

    one = operation("verdict")
    one.add_argument("--fingerprint", required=True, type=int)
    one.add_argument("--evaluator", required=True)
    one.add_argument("--report")
    several(one, "--unverified")

    one = operation("install-packages")
    one.add_argument("--task", required=True)
    one.add_argument("--approved")

    one = operation("register-copy")
    one.add_argument("--purpose", required=True)
    one.add_argument("--path")

    one = operation("record-commit")
    one.add_argument("--kind", required=True)
    one.add_argument("--commit", required=True)
    one.add_argument("--task")

    one = operation("record-check")
    one.add_argument("--level", required=True)
    one.add_argument("--result", required=True)
    one.add_argument("--task")
    one.add_argument("--fingerprint", type=int)

    one = operation("save")
    one.add_argument("--name", required=True)
    one.add_argument("--from", required=True)

    operation("status")
    operation("resume").add_argument("--operator-confirms")
    operation("sweep")
    flag(operation("close"), "--incomplete")
    operation("close-old").add_argument("--operator-confirms", required=True)

    one = operation("reclaim", run=False)
    one.add_argument("--operator-confirms")
    several(one, "--path")
    return parser, parsers


def operations() -> dict[str, list[str]]:
    """Every operation with its options, as the parser takes them."""
    return {name: [option for action in one._actions for option in action.option_strings] for name, one in _parser()[1].items()}


# --------------------------------------------------------------------------- #
# The guard (L12, L25, L34)
# --------------------------------------------------------------------------- #


#: With less free space than this in bytes, writing a small file can already fail.
_FULL = 20_000_000


def guard(run: Run | None, repo: Path, op: str, args: Mapping, deps: Deps) -> list[str]:
    """What has to hold before an operation changes anything. Returns notes. ``run`` is None only for ``begin`` and ``reclaim``.

    Raises ``Refusal`` with exit 4 when Git cannot be written, and with exit 2 for a setting that could run project code and for an
    integration branch that something else moved. A lost push block is only said.
    """
    full = disk_space.usage(repo)[0] < _FULL
    if full and run is not None:
        krun_worktree._shrink_stopped(run)  # needs no room itself, and gives Git and the record some
    try:
        krun_git.prove_writable(repo, deps.token(4))
    except Refusal:
        if op != "reclaim" or not full:  # reclaim frees space first
            raise
    if run is None:
        if _codex_builds(args):
            _refuse_settings(repo, ())
        return []
    if run.record["codexBuilds"]:
        _refuse_settings(repo, _worktrees_in_use(run, args.get("task")))
    notes = _look_at_push_block(run)
    if op not in AFTER_MOVE:
        _refuse_moved(run)
    return notes


def _codex_builds(args: Mapping) -> bool:
    return args.get("host") == "codex" or bool(args.get("codex_builds"))


def _worktrees_in_use(run: Run, task: str | None) -> list[str]:
    """The integration worktree and that of the task's newest attempt, if they exist."""
    attempts = run.record["tasks"].get(task, {}).get("attempts") or ()
    paths = [run.record["integration"]["path"], *(attempt["path"] for attempt in attempts[-1:])]
    return [path for path in paths if path and os.path.isdir(path)]


def _refuse_settings(repo: Path, trees: Sequence[str]) -> None:
    """Refuse any setting that could make Git start a program of the project, by name (L25)."""
    problems = dict.fromkeys(krun_git.vet_settings(repo, None))
    for tree in trees:
        try:
            problems.update(dict.fromkeys(krun_git.vet_settings(repo, tree)))
        except Refusal as refusal:
            # A folder that Git does not know as this worktree. No Git call can use it either, and resume and sweep must still run.
            if refusal.code != "worktree-mismatch":
                raise
    if problems:
        first = next(iter(problems))
        raise Refusal(first.code, "; ".join(problem.message for problem in problems),
                      dict.fromkeys(item for problem in problems for item in problem.items))


def _look_at_push_block(run: Run) -> list[str]:
    state = run.record["pushBlock"]
    if state is None:
        return []
    word = krun_pushblock.verify(run.repo, state)
    run.record["pushBlock"] = {**state, "state": word}
    if word != "no longer active":
        return []
    return [f"The push block is no longer active: {state['path']} or core.hooksPath was changed. Nothing stops a push by mistake now."]


def _refuse_moved(run: Run) -> None:
    known = run.record["integration"]
    if known["path"] is None:
        raise Refusal("begin-not-finished", "begin was stopped before this run had its integration worktree. Close this run and begin again")
    tip = krun_git.refs(run.repo).get(f"refs/heads/{known['branch']}")
    if tip != known["commit"]:
        now = tip or "gone"
        raise Refusal("integration-moved", f"{known['branch']} is {'at ' if tip else ''}{now}, but the record says {known['commit']}. If a krun call was "
                      "stopped, resume repairs the record. If something else moved it, the operator has to look at it first", (known["commit"], now))


# --------------------------------------------------------------------------- #
# One call
# --------------------------------------------------------------------------- #


@dataclass
class _Call:
    """What is known about this call so far. Whatever stops it, the answer and the log are made from this."""

    op: str | None = None
    args: dict = field(default_factory=dict)
    repo: str | None = None
    run_id: str | None = None
    notes: list[str] = field(default_factory=list)


def main(argv: Sequence[str] | None = None, deps: Deps = DEFAULT_DEPS) -> int:
    """Do one operation, log it once and print one JSON object. Returns the exit code."""
    call = _Call()
    with contextlib.redirect_stdout(sys.stderr):  # nothing else may reach standard output
        answer = _answer(call, list(sys.argv[1:] if argv is None else argv), deps)
    return _say(answer)


def _answer(call: _Call, given: list[str], deps: Deps) -> dict:
    data, refusal, question = {}, None, None
    try:
        _parse(call, given)
        result = _do(call, deps)
        exit, data = result.exit, result.data
        call.notes += result.notes
    except Refusal as stop:
        exit, refusal = stop.exit, {"code": stop.code, "message": stop.message, "items": list(stop.items)}
    except Question as stop:
        exit, question = stop.exit, {"code": stop.code, "text": stop.text, "options": list(stop.options), "items": list(stop.items)}
    except BaseException as error:
        exit, refusal = INTERNAL, {"code": "internal-error", "message": _where(error, call.run_id), "items": []}
    _log(call, data, exit, deps)
    return _shape(call.op, exit, run_id=call.run_id, data=data, refusal=refusal, question=question, notes=call.notes)


def _where(error: BaseException, run_id: str | None) -> str:
    """The kind of an unexpected error and the line of Kata that met it. Its text could hold anything, so it is left out."""
    here = os.path.dirname(os.path.abspath(__file__))
    lines = [frame for frame in traceback.extract_tb(error.__traceback__) if os.path.dirname(os.path.abspath(frame.filename)) == here]
    place = f" at {os.path.basename(lines[-1].filename)}:{lines[-1].lineno}" if lines else ""
    return f"unexpected {type(error).__name__}{place}. {'The state is as recorded. Run resume' if run_id else 'No run was changed'}"


def _parse(call: _Call, given: list[str]) -> None:
    """Fill in ``call`` from the arguments. What can be read of refused ones is kept, so that the refusal can be logged."""
    parser, parsers = _parser()
    if given and given[0] in parsers:
        call.op = given[0]
    call.args, call.repo, call.run_id = {"argv": given[1:]}, _option(given, "--repo"), _option(given, "--run")
    known = vars(parser.parse_args(given))
    del known["op"], known["repo"]
    known.pop("run", None)
    call.args = known


def _option(given: list[str], name: str) -> str | None:
    for number, part in enumerate(given):
        if part == name:
            return given[number + 1] if number + 1 < len(given) else None
        if part.startswith(f"{name}="):
            return part.partition("=")[2]
    return None


def _do(call: _Call, deps: Deps) -> OpResult:
    repo = Path(os.path.realpath(call.repo))
    if call.op in OPERATIONS:
        return _do_in_run(call, repo, deps)
    args = argparse.Namespace(**call.args)
    if call.op == "verify-install":
        with krun_env.own_environment(repo, temp_dirs=deps.temp_dirs):
            return verify_install(repo, args, deps)
    if call.op == "reclaim":
        with krun_env.own_environment(repo, temp_dirs=deps.temp_dirs):
            call.notes += guard(None, repo, call.op, call.args, deps)
            return krun_reclaim.reclaim(repo, args, deps)
    krun_resume.require_host({"host": args.host}, deps.environ)
    known = {"main": {"path": str(repo)}, "programDirs": _program_dirs(args.host, deps)}
    with krun_env.own_environment(repo, known, temp_dirs=deps.temp_dirs):
        if call.op == "preflight":
            return preflight(repo, known, args, deps)
        call.notes += guard(None, repo, call.op, call.args, deps)
        return begin(repo, known, args, deps, call)


def _do_in_run(call: _Call, repo: Path, deps: Deps) -> OpResult:
    op, run_id = call.op, call.run_id
    try:
        with krun_record.open_run(repo, run_id, None, write=False, deps=deps) as run:
            record = run.record
    except Refusal as refusal:
        if refusal.code != "no-run" or op not in ("status", "resume"):
            raise
        with krun_env.own_environment(repo, temp_dirs=deps.temp_dirs):
            raise krun_resume.no_record(repo, run_id, _calling_host(deps)) from None
    session = krun_record.session_id(record["host"], deps.environ)
    if op != "status":  # that always answers
        krun_resume.require_host(record, deps.environ)
        _refuse_other_checkout(repo, record["main"]["path"])
    module, name = OPERATIONS[op]
    with krun_env.own_environment(repo, record, temp_dirs=deps.temp_dirs), \
            krun_record.open_run(repo, run_id, session, write=op not in READ_ONLY, op=op, deps=deps) as run:
        if op not in READ_ONLY:
            call.notes += guard(run, repo, op, call.args, deps)
        if op in krun_permission.NEEDS_PERMISSION:
            krun_permission.require(run)
        if op == "task-start":
            krun_resume.require_agreement(run)
        return getattr(module, name)(run, argparse.Namespace(**call.args))


def _calling_host(deps: Deps) -> str:
    """The host of this session. When neither gives an id it is taken for Codex, where the answer is to stop."""
    return "claude" if krun_record.session_id("codex", deps.environ) is None and krun_record.session_id("claude", deps.environ) else "codex"


def _refuse_other_checkout(repo: Path, main: str) -> None:
    """``--repo`` is the operator's checkout. A worktree given there would be measured, and written to, in its place."""
    if str(repo) != main and os.path.isdir(main):
        raise Refusal("other-checkout", f"this run belongs to the checkout {main}. Give that as --repo", (main,))


def _log(call: _Call, data: Mapping, exit: int, deps: Deps) -> None:
    """One line in the action log of the run, whatever happened. A call that names no run of this project has no log."""
    if call.op is None or not call.repo or not call.run_id:
        return
    try:
        with krun_record.open_run(os.path.realpath(call.repo), call.run_id, None, write=False, deps=deps) as run:
            run.session = krun_record.session_id(run.record["host"], deps.environ)
            krun_record.log_action(run, call.op, call.args, data.get("files") or (), exit, data.get("commit"))
    except Refusal:  # there is no such run, or its record is damaged. The answer says so already
        pass
    except Exception as error:
        call.notes.append(f"This call could not be written to the run's action log ({type(error).__name__}).")


# --------------------------------------------------------------------------- #
# The installed copy (L30, L37)
# --------------------------------------------------------------------------- #


def _installed(platform: str, deps: Deps) -> dict:
    """The entry of ``current.json``. Refused with exit 6 when Kata is not installed for this platform."""
    try:
        entry = install_set.read_current(deps.install_root).get(platform)
    except install_set.SetError as error:
        raise Refusal("install-unreadable", f"{error} {_reinstall(platform)}", exit=ALTERED) from error
    if not isinstance(entry, dict) or not entry.get("path"):
        raise Refusal("not-installed", f"Kata is not installed for {platform}. {_reinstall(platform)}", (platform,), exit=ALTERED)
    return entry


def _program_dirs(host: str, deps: Deps) -> list[str]:
    """The folders that the operator gave to the installer with ``--program-dir`` (L31). Claude Code can work without a copy of its own."""
    try:
        folders = list((install_set.read_current(deps.install_root).get(host) or {}).get("programDirs") or ())
    except install_set.SetError as error:
        raise Refusal("install-unreadable", f"{error} {_reinstall(host)}", exit=ALTERED) from error
    if gone := [folder for folder in folders if not os.path.isdir(folder)]:  # as after an update of the Codex app (AM-95)
        raise Refusal(
            "program-folder-missing",
            f"Kata was installed with --program-dir {gone[0]}, and that folder is no longer there. {_reinstall(host)}. "
            "Give --program-dir the folder that holds the program now.",
            tuple(gone), exit=ALTERED,
        )
    return folders


def _refuse_altered(platform: str, deps: Deps) -> dict:
    """Refuse with exit 6 unless the installed copy, and on Codex the installed skills, are as the installer left them (L37)."""
    entry = _installed(platform, deps)
    if Path(entry["path"]) != Path(__file__).resolve().parents[1]:  # this very copy was compared when the call started
        problems = install_set.verify(entry["path"], os_name=deps.os_name)
        if problems:
            names = list(dict.fromkeys(item for problem in problems for item in problem.items))
            why = "; ".join(problem.message for problem in problems)
            raise Refusal("set-altered", f"Kata's installed copy is not as it was installed: {why}. {_reinstall(platform)}", names, exit=ALTERED)
    if platform == "codex":
        try:
            home = install_set._read_json(Path(entry["path"]).parent.parent / "host-codex.json").get("hostDir")
            found = install_set.check_host_files("codex", home or deps.home, entry["path"], os_name=deps.os_name)
        except (install_set.SetError, OSError) as error:
            raise Refusal("install-unreadable", f"the installed skills cannot be compared: {error}. {_reinstall(platform)}", exit=ALTERED) from error
        if found:
            names = [f"{one.path} ({one.kind})" for one in found]
            raise Refusal("skills-altered", f"installed skills are not as Kata left them: {', '.join(names[:5])}"
                          f"{f' and {len(names) - 5} more' if len(names) > 5 else ''}. {_reinstall(platform)}", names, exit=ALTERED)
    return entry


def verify_install(repo: Path, args: argparse.Namespace, deps: Deps) -> OpResult:
    """``--platform``. Compares the installed copy, and on Codex the installed skills, with their records. Changes nothing.

    ``data``: ``platform``, ``commit``, ``set`` and ``schema``. When ``--repo`` is a Kata checkout with newer commits, a note says so.
    """
    entry = _refuse_altered(args.platform, deps)
    commit, notes = entry["commit"], []
    if all((repo / "tools" / name).is_file() for name in ("krun.py", "kata_install.py")) and _head(repo) not in (None, commit):
        newer = krun_git.git(repo, "merge-base", "--is-ancestor", commit, "HEAD", check=False)
        if newer.exit == 0:
            notes.append(f"This Kata checkout is newer than the installed copy ({commit[:12]}). The copy is what runs. To use the new text and "
                         f"tools: {_reinstall(args.platform)}.")
    return OpResult({"platform": args.platform, "commit": commit, "set": entry["path"], "schema": install_set.SCHEMA}, notes=tuple(notes))


# --------------------------------------------------------------------------- #
# What preflight and begin look at
# --------------------------------------------------------------------------- #

#: What Kata cannot do (DESIGN section 4), on either host. The operator hears it before a run, not after.
LIMITS = (
    "A change that an evaluator makes to the work is detected, not prevented.",
    "Edits inside installed packages are not detected, and neither are files that Git ignores.",
    "The push block guards against mistakes. It can be bypassed on purpose.",
    "In automatic mode the host can approve requests, also from workers, that Kata does not see.",
    "A worker that is confirmed stopped means that nothing was found, not that nothing can be running.",
    "Kata cannot verify who typed an answer.",
    "Project hooks do not run for merges.",
    "A hostile worker that runs during an integration check could write into the folder that is being tested.",
    "A task check can be changed by a settings file that another worker planted above its worktree.",
    "Kata copies the changed and untracked files of the main checkout before a run. Files that Git ignores, such as .env, and later edits are not in the copy.",
)
#: What holds in addition where Codex conducts, or works for a run of Claude Code (``--codex-builds``).
CODEX_LIMITS = (
    "On Codex, tests, scans and hooks run with the sandbox setting of the session. Its usual setting blocks connections, on macOS and Linux also those on this machine; "
    "on Windows connections on this machine still work. With network access allowed they can also reach the internet and other services on this machine.",
    "On Windows a stopped Codex worker can never be confirmed, so a retry needs a new session.",
    "Submodules cannot be edited during a run on Codex.",
    "Scripts outside the hook folder run as they are in the worktree.",
)
APPROVALS = "about 8 + 4 x tasks"


def _head(repo: Path) -> str | None:
    done = krun_git.git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False)
    return done.out.strip() if done.exit == 0 else None


def _require_checkout(repo: Path, host: str) -> str:
    """Refuse where no run can start (L10). Returns the commit of ``<main>``."""
    common = krun_env.common_dir(repo)
    if host == "codex" and repo in krun_env.worktree_entries(common).values():
        main = common.parent if common.name == ".git" else common
        raise Refusal("linked-worktree", f"{repo} is a linked worktree. On Codex a run starts only from the main checkout. Switch to {main}", (str(main),))
    if (krun_git.setting(repo, "core.sparseCheckout") or "").casefold() in ("true", "yes", "on", "1"):
        raise Refusal("sparse-checkout", "this checkout holds only a part of the project, and the files that are left out would count as deleted. "
                      "Turn that off first: git sparse-checkout disable", ("core.sparseCheckout",))
    head = _head(repo)
    if head is None:
        raise Refusal("no-commits", 'this repository has no commit yet. Run this yourself, with the files you want: git add <files> && git commit -m "Initial commit"')
    return head


def _hidden_identity(repo: Path) -> str | None:
    """Kata leaves out every GIT_ variable (L12). Say so when its commits would then have another name or signature than the operator's own."""
    own = krun_env.operator_identity()
    if not own:
        return None
    questions = (("var", "GIT_AUTHOR_IDENT"), ("var", "GIT_COMMITTER_IDENT"), ("config", "--get-regexp", r"^(commit\.gpgsign|user\.signingkey|gpg\..*)$"))
    program, plain = krun_env.find_program("git", {"main": {"path": str(repo)}}), krun_env.operator_environ()
    answers = []
    for env in (plain, {**plain, **own}):
        done = [krun_env.run([program, *question], cwd=repo, env=env, timeout=krun_git.TIMEOUT) for question in questions]
        answers.append([(one.exit, one.out.rpartition(">")[0] if one.argv[1] == "var" else one.out) for one in done])
    if answers[0] == answers[1]:
        return None
    return (f"The name or the signature of commits comes from variables that Kata does not use: {', '.join(sorted(own))}. Its commits would have "
            "another one. Set the same with git config, or start the host without these variables")


def _starting_point(repo: Path) -> dict:
    """``start`` of the record (L11): the remote's default branch, otherwise the local one, and when it was last fetched."""
    known = krun_git.refs(repo)
    named = krun_git.git(repo, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", check=False).out.strip()
    current = f"refs/heads/{_branch(repo)}"
    places = (named, "refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master", current)
    ref = next((name for name in places if name in known), None)
    return {"ref": ref and ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"), "commit": known[ref] if ref else _head(repo),
            "lastFetched": _last_fetched(repo)}


def _branch(repo: Path) -> str | None:
    return krun_git.git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).out.strip() or None


def _last_fetched(repo: Path) -> str | None:
    try:
        return datetime.fromtimestamp((krun_env.common_dir(repo) / "FETCH_HEAD").stat().st_mtime, UTC).isoformat()
    except FileNotFoundError:
        return None


def _is_ignored(repo: Path, deps: Deps) -> bool:
    """True when Git ignores what Kata will put into ``.kata``, by whatever rule."""
    name = ".kata/krun-probe"
    asker = SimpleNamespace(repo=repo, dir=krun_env.common_dir(repo), deps=deps)  # there is no run yet
    return name in krun_sweep._ignored_names(asker, [name])


def _codex_version(repo: Path, known: Mapping, deps: Deps) -> str:
    asker = SimpleNamespace(record=known, common=krun_env.common_dir(repo))
    return krun_sandbox._version(asker, krun_sandbox._codex(asker, deps), deps)


# --------------------------------------------------------------------------- #
# preflight (L11, L35, section 4)
# --------------------------------------------------------------------------- #


def preflight(repo: Path, known: Mapping, args: argparse.Namespace, deps: Deps) -> OpResult:
    """``--host``. What the operator should know before a run. Proves that Git can be written, and changes nothing.

    ``data``: ``schema``, ``session`` (what the host recorded), ``start`` (``ref``, ``commit``, ``lastFetched``), ``main`` (``branch``, ``commit``),
    ``openRuns``, ``lastRun`` (the newest closed run, if its branch is not merged), ``kataIgnored``, ``codexVersion``, ``approvals``,
    ``free`` (bytes on the drive), ``oldWorktrees`` (the number of linked worktrees that no open run made), ``permissions`` (each way to approve, whether
    it is possible in this session, and why not) and ``stages``. Success here means that Kata could look, not that a run can start: ``stages`` says that.
    """
    krun_git.prove_writable(repo, deps.token(4))
    if args.host == "codex":
        _refuse_altered("codex", deps)
    head = _require_checkout(repo, args.host)
    info, start, branch = krun_permission.session_info(args.host, deps), _starting_point(repo), _branch(repo)
    session = krun_record.session_id(args.host, deps.environ)
    hidden = _hidden_identity(repo)
    notes = [f"A run asks for {APPROVALS} approvals. Questions and repairs add more."]
    if hidden:
        notes.append(f"{hidden}.{' Until then begin is refused.' if args.host == 'codex' else ''}")
    if start["commit"] != head:
        notes.append(f"The main checkout ({branch or 'no branch'}) is at {head[:12]}, and {start['ref']} is at {start['commit'][:12]}. Ask which commit to start from.")
    if (start["ref"] or "").startswith("origin/"):
        when = f"at the last fetch, {start['lastFetched']}" if start["lastFetched"] else "at the last fetch; nobody recorded when that was"
        notes.append(f"{start['ref']} is shown as it was {when}. Kata does not fetch.")
    version = None
    if args.host == "codex":
        try:
            version = _codex_version(repo, known, deps)
        except Refusal as refusal:
            notes.append(f"{refusal.message}. Without it begin is refused.")
        if info.sandbox_mode not in ("workspace-write", codex_session.UNKNOWN):
            notes.append(_unprotected(info.sandbox_mode))
    try:
        config = krun_record.config_in(repo)
        readable = True
    except Refusal as refusal:
        config, readable = {}, False
        notes.append(f"{refusal.message}. Until then begin is refused.")
    ways = krun_permission.ways(args.host, info, krun_permission.limits_for(info, known, krun_env.common_dir(repo), deps), config)
    possible = [way for way in ways if way["compatible"]]
    if not possible:
        why = dict.fromkeys(problem["message"] for way in ways if way["attended"] for problem in way["problems"])
        notes.insert(0, f"No run can start in this session as it is. {' '.join(why)}")
    runs = [{"runId": lock["runId"], "host": lock["host"], "openedAt": lock["openedAt"], "thisSession": session is not None and lock["session"] == session}
            for lock in krun_record.locks(repo)]
    if runs:
        alone = "A run on Codex never works beside another one, and two" if "codex" in (args.host, *(run["host"] for run in runs)) else "Two"
        notes.append(f"Open runs in this repository: {', '.join(run['runId'] for run in runs)}. "
                     f"Resume one, or close it. {alone} runs at once can get in each other's way.")
    free, old = disk_space.usage(repo)[0], _old_worktrees(repo, [run["runId"] for run in runs])
    if old:
        notes.append(f"The drive has {disk_space.shown(free)} free. {old} other worktrees belong to no open run. krun reclaim shows their size and which can go; it changes nothing by itself.")
    last = _unmerged_last_run(repo, {run["runId"] for run in runs}, (head, start["commit"]), notes, deps)
    ignored = _is_ignored(repo, deps)
    if not ignored:
        notes.append(".kata is not ignored by Git here. Ask whether Kata may add the line to .gitignore (begin --add-ignore-line).")
    if missing := [name for name in (krun_record.INTENT_INPUT, krun_record.CONFIG_INPUT) if not (repo / name).is_file()]:
        notes.append(f"{' and '.join(missing)} {'do' if missing[1:] else 'does'} not exist yet. begin copies INTENT.md and kata.config, and the run reads only these copies. "
                     "If this run is to have them, write them before begin.")
    if session is None:
        notes.append("The host gives no session id, so two sessions cannot be told apart. Work on a run in one session only.")
    if obstacle := krun_pushblock.obstacle(repo):
        notes.append(obstacle.message)
    notes.append("A push block stops every push from this repository, also one that has nothing to do with the run, until the run is closed; "
                 "in a sprint series that is after the final sprint.")
    return OpResult({
        "schema": install_set.SCHEMA,
        "session": {"surface": info.surface, "approvalPolicy": info.approval_policy, "approvalReviewer": info.approval_reviewer, "sandboxMode": info.sandbox_mode,
                    "network": info.network},
        "start": start, "main": {"branch": branch, "commit": head}, "openRuns": runs, "lastRun": last, "kataIgnored": ignored,
        "codexVersion": version, "approvals": APPROVALS, "free": free, "oldWorktrees": old, "permissions": ways,
        "stages": {
            "installed": True, "compatible": bool(possible),
            "repoReady": readable and not (args.host == "codex" and (hidden or version is None)) and not any("codex" in (args.host, run["host"]) for run in runs),
            "authorized": False, "started": any(run["thisSession"] for run in runs), "completed": False,
        },
    }, notes=(*notes, *LIMITS, *(CODEX_LIMITS if args.host == "codex" else ())))


def _old_worktrees(repo: Path, open_runs: Sequence[str]) -> int:
    """How many linked worktrees have no branch of an open run. Measuring them takes minutes, so only ``reclaim`` does that."""
    linked = [facts for path, facts in krun_git.worktrees(repo).items() if path != str(repo) and not set(Path(path).parts) & set(open_runs)]  # a check has no branch
    return sum(not (facts["branch"] or "").startswith(tuple(f"kata/{run_id}/" for run_id in open_runs)) for facts in linked)


def _unprotected(mode: str) -> str:
    """What another sandbox mode than workspace-write means for the run (L35)."""
    if mode == "read-only":
        why = "Workers cannot write anything then, so no task can be built."
    elif mode == "danger-full-access":
        why = ("Workers can then write everywhere, also into the main checkout, Git's folder and Kata's own records, and can use the network. "
               "Checks and hooks run without a sandbox too. This run is not protected.")
    else:
        why = "Kata does not know what it allows workers to do. This run is not protected."
    return f"This session's sandbox mode is {mode}, not workspace-write. {why}"


def _unmerged_last_run(repo: Path, open_runs: set[str], merged_into: Sequence[str], notes: list[str], deps: Deps) -> dict | None:
    """The newest run, if it is closed and its branch holds commits that neither the starting point nor ``<main>`` has (L11)."""
    try:
        folder = krun_record.newest_run(repo)
        if folder is None or folder.name in open_runs:
            return None
        with krun_record.open_run(repo, folder.name, None, write=False, deps=deps) as run:
            branch = run.record["integration"]["branch"]
    except Refusal as refusal:  # a damaged record of an old run does not stop a new one
        notes.append(f"The last run cannot be read: {refusal.message}")
        return None
    tip = krun_git.refs(repo).get(f"refs/heads/{branch}")
    if tip is None or any(krun_git.git(repo, "merge-base", "--is-ancestor", tip, commit, check=False).exit == 0 for commit in merged_into):
        return None
    notes.append(f"The last run, {folder.name}, is not merged: {branch} is at {tip[:12]}. Ask whether to start from it. If the operator chose to run again, recommend it.")
    return {"runId": folder.name, "branch": branch, "commit": tip}


# --------------------------------------------------------------------------- #
# begin (L5, L6, L10, L15, L34, L35)
# --------------------------------------------------------------------------- #

#: What only the operator can answer before there is a record. ``--accept <code>=<answer>`` gives the answer.
QUESTIONS = ("copy-size", "uncovered-folder", "sandbox-mode", "push-hook", "launch")
_IGNORE = ".gitignore"


def begin(repo: Path, known: Mapping, args: argparse.Namespace, deps: Deps, call: _Call) -> OpResult:
    """Start a run. Every rule and question comes first; then the record and its lock, and after those what they describe.

    When anything fails, everything that was made is taken back. When that fails too, the run stays open, so that ``close`` or
    ``close-old`` can finish it, and a note says so. After a kill, ``resume``, ``close-old`` or the next ``begin`` find what is left.

    With ``--ask-once`` every question is in one text, and one answer with its hash (``--shown``) is enough.

    ``data``: ``integration`` (``branch``, ``path``, ``commit``), ``start``, ``approval``, ``scope``, ``attended``, ``surface``, ``codexVersion``, ``pushBlock``, ``files``.
    """
    host, builds, session = args.host, _codex_builds(vars(args)), krun_record.session_id(args.host, deps.environ)
    if host == "codex":
        _refuse_altered("codex", deps)
        if not (args.goal_paused or "").strip() and not args.ask_once:
            raise Refusal("goal-not-paused", "on Codex a goal or persistent mode must be paused before a run. Ask the operator, and give the answer with --goal-paused", ("--goal-paused",))
        if args.worktree_root is not None:
            raise Refusal("worktree-root-on-codex", "on Codex the worktrees lie in .kata/worktrees, so --worktree-root is not used", ("--worktree-root",))
    answers, scope = _accepted(args.accept), krun_permission.scope_from(args, host)
    if args.approval == codex_session.FULL and not (args.ask_once and scope["paths"] and (scope["maxTasks"] or scope["maxHours"])):
        raise Refusal("full-access-needs-scope", "with full-access nobody reviews and nothing confines the run, so the operator decides once about all of it: use --ask-once, "
                      "--path for what may change, and --max-tasks or --max-hours", ("--ask-once", "--path", "--max-tasks", "--max-hours"))
    if args.goal_paused:
        answers["goal-paused"] = args.goal_paused
    _require_checkout(repo, host)
    if open_runs := [lock["runId"] for lock in krun_record.locks(repo) if "codex" in (host, lock["host"])]:
        # create_run decides this. Said here as well, because the open run's own push block would otherwise be asked about first.
        raise Refusal("run-open", f"another run is open in this repository: {', '.join(open_runs)}. Resume it, or close it", open_runs)
    info, config = krun_permission.session_info(host, deps), krun_record.config_in(repo)
    limits = krun_permission.limits_for(info, known, krun_env.common_dir(repo), deps) if args.approval == codex_session.FULL else None
    status, problems = krun_permission.judge(host, args.approval, args.attended, info, limits, config)
    if problems:
        raise Refusal(problems[0].code, " ".join(problem.message for problem in problems), [item for problem in problems for item in problem.items])
    start = _start_from(repo, args.start_commit)
    if hidden := _hidden_identity(repo):
        if builds:
            raise Refusal("git-variables", hidden, sorted(krun_env.operator_identity()))
        call.notes.append(f"{hidden}.")
    version = _codex_version(repo, known, deps) if builds else None
    ignored = _is_ignored(repo, deps)
    if not ignored and not args.add_ignore_line and not args.ask_once:
        raise Refusal("kata-not-ignored", ".kata is not ignored by Git here. Ask the operator, then use --add-ignore-line, which adds it to .gitignore", (_IGNORE,))
    obstacle, state = krun_pushblock.obstacle(repo), krun_fingerprint.measure_main(repo)
    launch = None
    if args.ask_once:
        launch = _launch(repo, args, session, start, info, scope, config, ignored=ignored, obstacle=obstacle, state=state)
        _ask_once(answers, launch, args.shown)
    elif info.sandbox_mode not in ("workspace-write", codex_session.UNKNOWN):
        _ask(answers, "sandbox-mode", f"{_unprotected(info.sandbox_mode)} Go on like this, or switch the setting first?", ("go on", "switch first"))
    if not launch and args.push_block == "yes" and obstacle and obstacle.code != "hooks-path-set":
        _ask(answers, "push-hook", f"{obstacle.message} Go on without a push block?", ("go on", "stop"), obstacle.items)
    if not launch and state.too_large:
        _ask(answers, "copy-size", f"Kata copies the changed and untracked files of the main checkout first. That is {state.size / 1e6:.0f} MB. Copy them?", ("copy", "stop"))
    if not launch and state.uncovered:
        _ask(answers, "uncovered-folder", f"The copy cannot hold these: {', '.join(state.uncovered)}. Go on without them?", ("go on", "stop"), state.uncovered)

    run_id = krun_record.new_run_id(args.slug, deps)
    record = {
        "runId": run_id, "host": host, "attended": args.attended, "codexBuilds": builds, "surface": info.surface, "codexVersion": version, "start": start,
        "approval": krun_permission.entry(args.approval, status, info), "scope": scope,
        "programDirs": known["programDirs"], "basePythons": krun_packages.base_pythons(repo, deps), "beginAnswers": answers,
        "refsAtStart": krun_git.refs(repo),
    }
    before, notes = _read_ignore(repo), []
    try:
        with krun_record.create_run(repo, record, session, deps=deps) as run:
            if launch:
                krun_env.write_in(run.dir, "launch.md", f"{launch.text}\n\nShown as {launch.shown}. The operator's answer: {answers['launch']}\n".encode(), new=True)
            _fill(run, args, state, notes, add_line=not ignored)
    except BaseException as error:
        if not (isinstance(error, Refusal) and error.code in ("run-open", "run-exists")):  # then create_run made nothing of its own
            _take_back(repo, run_id, session, before, deps, call)
        raise
    call.run_id = run_id
    call.notes += notes
    if builds and host != "codex":  # preflight could not know that Codex takes part
        call.notes += CODEX_LIMITS
    if status != "matches":
        call.notes.append("The approval mode is what the operator said. Kata could not check it.")
    known = run.record["integration"]
    return OpResult({
        "integration": {name: known[name] for name in ("branch", "path", "commit")}, "start": start,
        "approval": {name: value for name, value in run.record["approval"].items() if name != "files"},
        "scope": krun_permission.facts(run), "attended": args.attended, "surface": info.surface, "codexVersion": version, "pushBlock": run.record["pushBlock"]["state"], "commit": None, "files": [] if ignored else [_IGNORE],
    })


def _accepted(given: Sequence[str] | None) -> dict[str, str]:
    answers = {}
    for one in given or ():
        code, _, answer = one.partition("=")
        if code not in QUESTIONS or not answer.strip():
            raise Refusal("bad-arguments", f'--accept takes <code>="<the operator\'s words>", with one of {", ".join(QUESTIONS)}', ("--accept",))
        answers[code] = answer
    return answers


def _ask(answers: Mapping[str, str], code: str, text: str, options: Sequence[str], items: Sequence[str] = ()) -> None:
    """The last option is the one that starts nothing. Any other words count as the operator's yes, and the record keeps them."""
    if code not in answers:
        raise Question(code, text, options, items)
    if answers[code].strip().casefold() == options[-1]:
        raise Refusal("operator-stopped", f"the operator's answer to {code} is {options[-1]!r}, so no run was started", (code,))


def _launch(repo: Path, args: argparse.Namespace, session: str | None, start: Mapping, info: codex_session.SessionInfo, scope: Mapping, config: Mapping, *,
            ignored: bool, obstacle: krun_env.Problem | None, state: krun_fingerprint.MainState) -> krun_permission.Launch:
    """Everything that the operator decides at the start, from the same facts that begin uses (continuous-runs C4)."""
    wanted = args.push_block == "yes"
    # An answer starts one run: the next one finds another list of runs. And what the checks start may not change behind the text.
    runs = sorted(folder.name for folder in krun_record._run_folders(krun_env.common_dir(repo)))
    one = krun_permission.Launch([args.host, session, args.slug, bool(args.codex_builds), args.worktree_root, runs, config])
    one.add(f"Project: {repo}, from {start['ref'] or 'commit'} at {start['commit'][:12]}.", f"{repo} {start['commit']}")
    krun_permission.describe(one, host=args.host, way=args.approval, attended=args.attended, info=info, scope=scope, config=config,
                             push_block=wanted and obstacle is None)
    one.add("Pushes: " + (obstacle.message if wanted and obstacle else "blocked in this repository until the run is closed." if wanted else "not blocked, as chosen."))
    if state.copies:
        one.add(f"The main checkout has {len(state.copies)} changed or untracked files, {state.size / 1e6:.0f} MB. Kata copies them into its record first and does not change them.",
                f"copies them, {'more' if state.too_large else 'not more'} than usual")
    if state.uncovered:
        one.add(f"The copy cannot hold these, and goes on without them: {', '.join(state.uncovered)}.")
    one.add(".kata is ignored by Git already." if ignored else "Adds the line .kata/ to .gitignore, because Git does not ignore it yet.")
    one.add("No /goal and no persistent mode is active in this chat. If one is, clear it before you answer: it could restart work past a stop.")
    return one


def _ask_once(answers: Mapping[str, str], launch: krun_permission.Launch, shown: str | None) -> None:
    if "launch" in answers and shown != launch.shown:
        again = "Something in it is not as it was when the operator answered, so the answer does not count for this. " if shown else ""
        raise Question("launch", f"{again}{launch.text}", ("start", "stop"), (launch.shown,))
    _ask(answers, "launch", launch.text, ("start", "stop"), (launch.shown,))
    said = krun_permission.reads_as(answers["launch"])
    if said == "no":
        raise Refusal("operator-stopped", f"the operator's answer is {answers['launch']!r}, so no run was started", ("launch",))
    if said == "unclear":
        raise Question("launch", f"The answer {answers['launch']!r} is no clear yes. Change the options if the operator wants something else, and ask for an answer that begins with yes or no. "
                       f"{launch.text}", ("start", "stop"), (launch.shown,))


def _start_from(repo: Path, given: str) -> dict:
    """``start`` of the record for ``--start-commit``: a commit id, or the name of a branch or tag."""
    done = None if given.startswith("-") else krun_git.git(repo, "rev-parse", "--verify", "--quiet", f"{given}^{{commit}}", check=False)
    if done is None or done.exit != 0:
        raise Refusal("unknown-commit", f"{given!r} is not a commit of this repository", (given,))
    commit, start = done.out.strip(), _starting_point(repo)
    if not commit.startswith(given):
        start["ref"] = given
    elif commit != start["commit"]:
        start["ref"] = None
    return {**start, "commit": commit}


def _fill(run: Run, args: argparse.Namespace, state: krun_fingerprint.MainState, notes: list[str], *, add_line: bool) -> None:
    """Everything after the lock. Each thing is recorded before it is made, so that a crash leaves nothing unexplained."""
    repo = run.repo
    _copy_inputs(run, notes)
    project_copy.clear_dead(None)
    if add_line:
        _add_ignore_line(repo, run.deps)
        state = krun_fingerprint.measure_main(repo)
    krun_fingerprint.copy_main(run, state)
    path = krun_worktree.create_integration(run, worktree_root=os.path.realpath(args.worktree_root) if args.worktree_root else None)
    _install_push_block(run, path, args.push_block == "yes", notes)
    if run.record["codexBuilds"]:
        krun_hooks.save_hooks(run)
    run.save()


def _copy_inputs(run: Run, notes: list[str]) -> None:
    """``INTENT.md`` and ``kata.config`` as they are now. From here on every operation reads only these copies."""
    for name in (krun_record.INTENT_INPUT, krun_record.CONFIG_INPUT):
        try:
            data = krun_env.read_in(run.repo, name)
        except FileNotFoundError:
            if name == krun_record.INTENT_INPUT:
                notes.append(f"{name} does not exist, so an evaluator will have no copy of it. If it is to have one, close this run now, write the file and begin again.")
            continue
        krun_env.write_in(run.dir, f"inputs/{name}", data, new=True)
    krun_record.config(run)


def _install_push_block(run: Run, worktree: Path, wanted: bool, notes: list[str]) -> None:
    """Install and prove the hook (L34), or say that nothing blocks a push."""
    if not wanted:
        run.record["pushBlock"] = {**krun_pushblock.planned(run.repo, run.dir.name), "state": "declined", "sha256": None}
        notes.append("No push block is active, as the operator chose.")
        return
    if obstacle := krun_pushblock.obstacle(run.repo):
        run.record["pushBlock"] = krun_pushblock.install(run.repo, run.dir.name)
        notes.append(obstacle.message)
        return
    item = krun_record.plan_item(run, "hook", krun_pushblock.planned(run.repo, run.dir.name)["path"], "push block")
    run.record["pushBlock"] = krun_pushblock.install(run.repo, run.dir.name)
    krun_record.set_item(run, item, "created")
    if not krun_pushblock.prove(run.repo, worktree):
        raise Refusal("push-block-unproven", "the push block was installed, but Git did not run it. Begin again, or use --push-block no")


def _read_ignore(repo: Path) -> bytes | None:
    try:
        return krun_env.read_in(repo, _IGNORE)
    except FileNotFoundError:
        return None


def _with_line(before: bytes | None) -> bytes:
    text = before or b""
    end = b"\r\n" if b"\r\n" in text else b"\n"
    return text + (b"" if not text or text.endswith(b"\n") else end) + b".kata/" + end


def _add_ignore_line(repo: Path, deps: Deps) -> None:
    krun_env.write_in(repo, _IGNORE, _with_line(_read_ignore(repo)))
    if not _is_ignored(repo, deps):
        raise Refusal("kata-not-ignored", "the line for .kata was added to .gitignore, but another rule there overrides it", (_IGNORE,))


# --------------------------------------------------------------------------- #
# Taking a failed begin back
# --------------------------------------------------------------------------- #


class _TakenBack(Exception):
    """Leaves the block of ``open_run`` without saving a record that no longer exists."""


def _take_back(repo: Path, run_id: str, session: str | None, ignore: bytes | None, deps: Deps, call: _Call) -> None:
    """Remove everything that a failed ``begin`` made, and its lock last. What cannot be removed keeps the run open."""
    common = krun_env.common_dir(repo)
    try:
        if not os.path.lexists(krun_record._lock_path(common, run_id)):  # no run yet: at most its folder
            if os.path.lexists(common / "kata" / "runs" / run_id):
                with krun_record._mutex(repo, common, "begin", deps):
                    krun_record._remove_unstarted(common)
            return
        with contextlib.suppress(_TakenBack), krun_record.open_run(repo, run_id, session, write=True, op="begin", deps=deps) as run:
            _remove_made(run)
            if _read_ignore(repo) == _with_line(ignore):
                if ignore is None:
                    krun_env.remove_in(repo, _IGNORE)
                else:
                    krun_env.write_in(repo, _IGNORE, ignore)
            krun_record.discard(run)
            raise _TakenBack
    except Exception as second:
        why = second.message if isinstance(second, Refusal) else type(second).__name__
        call.run_id = run_id
        call.notes.append(f"begin could not take everything back ({why}). Run {run_id} is still open. Close it with `krun close`, or from another session with "
                          "`krun close-old`, before you begin again.")


def _remove_made(run: Run) -> None:
    """Worktree, branch, hook and empty folders. No worker has seen them and the branch holds no commit of its own, so nobody's work is lost."""
    krun_sweep.settle_planned(run)
    left = []
    for item in krun_sweep._live(run, "worktree"):
        done = krun_worktree._delete_worktree(run, item)
        left += [] if done.removed else [done.why]
    if left:
        raise Refusal("still-there", "; ".join(left))
    for item in krun_sweep._live(run, "branch"):
        # Only while the branch is still at the commit that begin gave it.
        krun_git.git(run.repo, "update-ref", "-d", f"refs/heads/{item['name']}", run.record["start"]["commit"])
        krun_record.set_item(run, item["id"], "removing")
        krun_record.set_item(run, item["id"], "removed")
    krun_sweep._remove_push_block(run, krun_sweep.Report())
    krun_sweep._remove_empty_places(run)
    with contextlib.suppress(Refusal, OSError):  # something else lies there
        for name in (".kata/worktrees", ".kata"):
            krun_env.remove_in(run.repo, name)
