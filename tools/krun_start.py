"""krun_start.py - ``start-checks``: what has to be known before a run builds anything.

It saves the frozen plan, then, as far as the host needs it (table in L32): proves the sandbox, looks where the project's
modules load from, runs the project's tests once on the starting commit, looks for files they leave behind, runs the project's
security scan, signs one throwaway commit, and tests the commit hooks.

Whatever only the operator can decide is saved first and then raised as one ``Question``. The conductor records the answer with
``choice`` and calls ``start-checks`` again. It runs everything again, applies the recorded choices exactly as they are named,
and asks only about the rest. ``startingCheck.done`` becomes true at the very end and nowhere else.

A question is raised after its throwaway worktree is gone, so that a command killed at that moment leaves nothing behind.
Tests, scan and hooks run through ``krun_sandbox.confined`` and nowhere else, and no question offers another way.

Contract: DESIGN L18 (leftovers), L22, L24, L25, L26 (what a plan may own), L27, L29, L32, and "killed" in section 4.
"""
from __future__ import annotations

import os
from argparse import Namespace
from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

import krun_checks
import krun_documents
import krun_env
import krun_hooks
import krun_packages
import krun_permission
import krun_plan
import krun_record
import krun_resume
import krun_sandbox
import krun_worktree
from krun_env import OpResult, Question, Refusal
from krun_git import git
from krun_plan import Plan
from krun_record import Run

#: Seconds that signing one commit may take. A program that waits for a passphrase nobody types is stopped then.
SIGN_WAIT = 60.0

#: How much of a test's or a scan's output a question shows, in characters.
_SHOWN = 2000

STOP = "stop"
SCAN_SETTINGS = ("required", "when-available", "off")

#: Exit codes of a shell for a program that it cannot start or find.
_NOT_STARTED = (126, 127)


def op_start_checks(run: Run, args: Namespace) -> OpResult:
    """``--plan F [--scan "<command>"]``. The conductor repeats it after each answer until it exits 0.

    ``F`` is relative to ``<main>``, or an absolute path in it with links resolved. After a sprint that has passed, ``F`` is the plan of the
    next sprint, in the integration worktree (L6). Tests and scan do not run again then: the evaluation has just tested that state. ``data`` has ``plan``, ``startingCheck`` and ``hooks``
    (states by name). Notes that belong to a question or a refusal are at the end of its text.
    """
    _refuse_open_question(run)
    notes: list[str] = []
    later = bool(run.record["plan"]["commit"])
    if later:
        _refuse_unfinished(run, notes)
    plan, data = _read_plan(run, args.plan, krun_worktree._integration(run)[0] if later else run.repo)
    _refuse_unusable(run, plan)
    try:
        if later:
            _start_sprint(run, plan, args.scan, notes)
        else:
            _start(run, plan, data, args.scan, notes)
    except Question as question:
        raise Question(question.code, _with(question.text, notes), question.options, question.items) from question
    except Refusal as refusal:
        raise Refusal(refusal.code, _with(refusal.message, notes), refusal.items, exit=refusal.exit) from refusal
    if left := krun_worktree.leftover_throwaway(run):
        notes.append(f"The throwaway worktree {left['name']} could not be deleted: {left['why']}. Run `krun sweep` before the next check.")
    facts = {
        "plan": dict(run.record["plan"]), "startingCheck": dict(run.record["startingCheck"]),
        "hooks": dict((run.record["hooksAtStart"] or {}).get("states") or {}), "commit": None, "files": [],
    }
    return OpResult(facts, 0, tuple(dict.fromkeys(notes)))


def _with(text: str, notes: Iterable[str]) -> str:
    return "\n\n".join([text, *dict.fromkeys(notes)])


def _start(run: Run, plan: Plan, data: bytes, scan: str | None, notes: list[str]) -> None:
    conducts = run.record["host"] == "codex"
    _save_plan(run, plan, data, notes)
    if conducts:
        _raise(run, _check_tests(run, plan, scan, notes))
    else:
        notes.append("Claude Code runs the project's tests and its security scan as usual. start-checks ran neither.")
    if conducts or run.record["codexBuilds"]:
        _raise(run, _check_commits(run, plan, notes))
    run.record["startingCheck"]["done"] = True
    commit = run.record["integration"]["commit"]
    if krun_resume.plan_hash(run, commit, plan.path) == plan.sha256:
        krun_resume.follow_freeze(run, commit, commit)
        notes.append(f"The plan is already committed, in {commit[:12]}, so it is frozen now. Make a freeze commit only for its documents, contracts "
                     "and package seeds that are not committed yet, and leave the plan out of it.")
    run.save()


def _start_sprint(run: Run, plan: Plan, scan: str | None, notes: list[str]) -> None:
    """Check the plan of the next sprint. The current plan holds until the freeze commit that brings this one."""
    known = run.record["plan"]
    if (plan.path, plan.sha256) == (known["path"], known["sha256"]):
        raise Refusal("already-frozen", f"{plan.path} is the plan that the run has already", (plan.path,))
    used = {task.casefold() for task in (*krun_worktree._plan(run).tasks, *run.record["tasks"])}  # a branch is named after the task
    if again := [task for task in plan.tasks if task.casefold() in used]:
        raise Refusal("task-used", f"an earlier sprint of this run has tasks with these ids: {', '.join(again)}. Give them new ones", again)
    if any(plan.fixes_tests.values()):
        notes.append("fixes_tests has no effect in a later sprint: every test that is not skipped passed in the last evaluation.")
    if scan:
        notes.append("The security scan belongs to the start of the run and was not repeated.")
    run.record["nextPlan"] = {"path": plan.path, "sha256": plan.sha256, "done": False}
    run.save()
    if run.record["codexBuilds"]:
        _raise(run, _check_commits(run, plan, notes))
    run.record["nextPlan"]["done"] = True
    commit = run.record["integration"]["commit"]
    if krun_resume.plan_hash(run, commit, plan.path) == plan.sha256:  # it was committed as a document before
        krun_resume.follow_freeze(run, commit, commit)
    run.save()


def _raise(run: Run, found: Question | Refusal | None) -> None:
    """Stop with what one part found. Its facts are in the record before the operator hears of it."""
    if found is None:
        return
    run.save()
    run.deps.fault("start-result-saved")
    raise found


# --------------------------------------------------------------------------- #
# The plan (L8, L24, L26)
# --------------------------------------------------------------------------- #


def _refuse_open_question(run: Run) -> None:
    """An open question means that something is not decided yet."""
    waiting = [str(question["id"]) for question in run.record["questions"] if question["scope"] == "run" and question["answer"] is None]
    if waiting:
        raise Refusal("question-open", f"the operator has not answered question {', '.join(waiting)}. Record the answer first", waiting)


def _refuse_unfinished(run: Run, notes: list[str]) -> None:
    """After the freeze commit only the next sprint starts here, from a sprint that is built, checked and judged (L6, L24)."""
    said = krun_record.last_verdict(run) or {}
    why, items = "", []
    if said.get("verdict") not in ("PASS", "UNVERIFIED"):
        why = f"the last evaluation ended with {said['verdict']}" if said else "it has no finished evaluation"
    elif items := [task for task in krun_worktree._plan(run).tasks if krun_record.task_state(run, task) != "merged-and-checked"]:
        why = f"these tasks are not merged and checked: {', '.join(items)}"
    elif items := krun_resume.work_since(run, said["tested"]):
        why = f"these commits came after its evaluation: {', '.join(items)}"
    if why:
        raise Refusal("already-frozen", f"the plan is committed, and its work has not passed: {why}. Only a contract commit changes this plan. "
                      "The plan of a next sprint comes after a sprint that has passed", items)
    if said["verdict"] == "UNVERIFIED":
        text = f"the last sprint ended UNVERIFIED, for {', '.join(said['unverified'])}"
        if not run.record["attended"]:
            raise Refusal("sprint-unverified", f"{text}. Nobody is there to decide, so the series stops here", said["unverified"])
        notes.append(f"Attention: {text}. Go on only if the operator has decided that.")


def _read_plan(run: Run, given: str, root: Path) -> tuple[Plan, bytes]:
    """The frozen plan in ``root``. It is not committed yet, and its hash ties the freeze commit to it."""
    place = Path(os.path.normpath(root / given))
    if not place.is_relative_to(root) or place == root:
        raise Refusal("outside-project", f"{given} does not lie in {'the main checkout' if root == run.repo else root}", (given,))
    path = place.relative_to(root).as_posix()
    try:
        data = krun_env.read_in(root, path)
    except OSError as error:
        raise Refusal("plan-missing", f"the plan {path} cannot be read: {error.strerror or error}", (path,)) from error
    text = data.decode("utf-8", "surrogateescape")
    return krun_plan.parse_plan(text, path, codex_builds=run.record["codexBuilds"]), data


def _refuse_unusable(run: Run, plan: Plan) -> None:
    """Everything that can be refused without running anything. The record is not touched yet."""
    krun_permission.refuse_outside(run, plan)
    if krun_permission.writes_documents(run):
        krun_documents.refuse_unusable(plan)
    config = krun_record.config(run)
    declared = {runner["id"] for runner in config.get("testRunners", [])}
    named = {entry["runner"] for entries in plan.verify.values() for entry in entries if "runner" in entry}
    if unknown := sorted(named - declared):
        raise Refusal("unknown-runner", f"the plan names test runners that kata.config does not declare: {', '.join(unknown)}", unknown)
    if run.record["host"] == "codex" and (setting := config.get("securityScan", "when-available")) not in SCAN_SETTINGS:
        raise Refusal("bad-config", f"securityScan in kata.config is {setting!r}. It can be {', '.join(SCAN_SETTINGS)}", ("securityScan",))
    if run.record["codexBuilds"] and (files := krun_hooks.plan_conflicts(run, plan)):
        raise Refusal("plan-owns-hook-files", f"the plan gives a task files of the project's hook folder that hooks may call: {', '.join(files)}. "
                      "A task may own only the hook files themselves, because the starting version of the rest runs during the whole run", files)


def _save_plan(run: Run, plan: Plan, data: bytes, notes: list[str]) -> None:
    """Make this the plan of the run, and drop the choices that it no longer allows.

    The record comes first and says that nothing is done, so a kill before the copy is written leaves no plan that counts as checked.
    """
    known, check, choices = run.record["plan"], run.record["startingCheck"], run.record["choices"]
    if known["sha256"] not in (None, plan.sha256):
        notes.append("The plan changed since the last start-checks. The saved copy was replaced.")
    fixed = {name for names in plan.fixes_tests.values() for name in names}
    skipped = _chosen(run, "skip-test")  # a skip replaced the earlier choice, and the record keeps both
    dropped = [choice for choice in choices if choice["kind"] == "expect-fix" and choice["name"] not in fixed | skipped]
    if dropped:
        names = ", ".join(choice["name"] for choice in dropped)
        notes.append(f"The plan no longer has a task that fixes these tests, so the choice expect-fix was dropped: {names}.")
    run.record["choices"] = [choice for choice in choices if choice not in dropped]
    known.update(path=plan.path, commit=None, sha256=plan.sha256)
    check.update(done=False, scan=None, signing=None)
    run.save()
    krun_env.write_in(run.dir, f"inputs/{krun_record.PLAN_INPUT}", data)


def _chosen(run: Run, kind: str) -> set[str | None]:
    return {choice["name"] for choice in run.record["choices"] if choice["kind"] == kind}


# --------------------------------------------------------------------------- #
# The project's tests and its scan, when Codex conducts (L24, L29, L18)
# --------------------------------------------------------------------------- #


def _check_tests(run: Run, plan: Plan, scan: str | None, notes: list[str]) -> Question | Refusal | None:
    """Origins, starting check, leftover files and scan in one throwaway worktree. The first that stops the run ends it."""
    commit, check = run.record["start"]["commit"], run.record["startingCheck"]
    with krun_checks.prepared(run, "starting check", commit, notes=notes) as root:
        if krun_permission.writes_documents(run):
            check.update(result=None, failed=[], noTests=True, leftovers=[])
            notes.append("This run writes only documents, so the project's own tests did not run, and nobody knows whether they pass.")
            return _run_scan(run, root, scan, notes)
        if found := _check_origins(run, root):
            return found
        if not _has_tests(run, commit):
            check.update(result=None, failed=[], noTests=True, leftovers=[])
            notes.append("The starting commit has no test files that Kata knows (Python, TypeScript, JavaScript), so no starting check ran.")
        else:
            result = krun_checks.run_check(run, "starting", root=root)  # what the sandbox had to say, ``prepared`` has said
            left, changed = _left_behind(run, root)
            failed = sorted(name for name, status in result.tests.items() if status == "failed")
            check.update(result=result.id, failed=failed, noTests=False, leftovers=left)
            run.save()
            if changed:
                notes.append(f"The project's tests change tracked files: {', '.join(changed)}. After a task's check that can block its commit.")
            if found := _ask_about_tests(run, plan, result) or _refuse_leftovers(run, left):
                return found
        return _run_scan(run, root, scan, notes)


def _has_tests(run: Run, commit: str) -> bool:
    from contract_gate import find_test_files  # here, because it loads the parser

    names = git(run.repo, "ls-tree", "-r", "-z", "--name-only", commit).out.split("\0")[:-1]
    return any(PurePosixPath(name).name not in ("conftest.py", "__init__.py") for name in find_test_files(names))


def _check_origins(run: Run, root: Path) -> Question | None:
    """Ask when a test could load a module from another checkout, or nothing is known about it.

    One look-up covers one Python environment. Vitest and Jest start no Python, so they need none.
    """
    environments: dict[str | None, dict[str, str]] = {}
    for runner in krun_record.config(run).get("testRunners") or [None]:
        if runner is None or runner["kind"] not in ("vitest", "jest"):
            env = krun_env.check_env(run.record, root, runner, environ=run.deps.environ)
            environments.setdefault(env.get("KATA_CHECK_PYTHON"), env)
    problems = [problem for env in environments.values() for problem in krun_packages.import_origins(run, root, env, deps=run.deps)]
    if not problems:
        return None
    places = ", ".join(sorted({env["UV_PROJECT_ENVIRONMENT"] for env in environments.values() if "UV_PROJECT_ENVIRONMENT" in env}))
    lines = [
        "The project's Python modules would not all be loaded from the checkout that is tested, so its tests would prove nothing:",
        *(f"- {problem.message}" for problem in problems),
        f"Kata installs nothing here. The checks use {places or 'no Python environment, because none was found'}. That is the .venv beside the "
        "pyproject.toml of the runner's folder in the main checkout, or an environment from an approved install. Put it in order, then answer, and "
        "start-checks looks again.",
    ]
    if run.record["host"] == "codex":
        lines.append("If Codex's config.toml has include_only under [shell_environment_policy], it must also name PYTHONPATH.")
    return Question("import-origins", "\n".join(lines), (STOP, "check again"), dict.fromkeys(item for problem in problems for item in problem.items))


def _left_behind(run: Run, root: Path) -> tuple[list[str], list[str]]:
    """The files that the tests made and Git does not ignore, and the tracked files that they changed."""
    links = run.record["packages"]["links"].get(str(root), {})
    made = git(run.repo, "ls-files", "--others", "--exclude-standard", "-z", worktree=root).out.split("\0")[:-1]
    changed = git(run.repo, "diff", "--name-only", "-z", "HEAD", worktree=root).out.split("\0")[:-1]
    return sorted(name for name in made if name.split("/", 1)[0] != ".kata" and name not in links), sorted(changed)


def _refuse_leftovers(run: Run, left: Sequence[str]) -> Refusal | None:
    if not left:
        return None
    return Refusal(
        "leftover-files",
        f"the project's tests leave files behind that Git does not ignore: {', '.join(left)}. They would block every commit. Let Git ignore each one, "
        f"for example with a line in {run.common / 'info' / 'exclude'}, then repeat start-checks. An ignored file keeps a worktree at the end of the "
        "run, unless the name of its folder is in rebuildable in kata.config.", left)


def _ask_about_tests(run: Run, plan: Plan, result: krun_checks.CheckResult) -> Question | None:
    """What to ask about a starting check that did not pass: stop, or one choice for each test that failed by name.

    A failure that names no test cannot be left out. Then only stop is offered, also when named tests failed beside it.
    """
    failed = {name for name, status in result.tests.items() if status == "failed"}
    names = sorted(failed - (_chosen(run, "expect-fix") - _chosen(run, "skip-test")))
    if result.verdict == krun_checks.PASS and not names:
        return None
    named = {f"{name} fails" for name in names}  # the words of ``judge``
    others = [reason for reason in result.reasons if reason not in named and not (names and reason.startswith("it was not shown that"))]
    lines = ["The project's own tests do not pass on the starting commit, before anything was built:", *(f"- {reason}" for reason in result.reasons)]
    lines.append(f"The end of the output, which is in {run.dir / 'results' / f'{result.id}.log'}:\n{_end_of_log(run, result.id)}")
    lines.append("The sandbox of this Codex session may be the cause, for example when a test needs a connection, also one on this machine, or the home folder. "
                 "Tests run with the sandbox setting of the session. The operator can change it in Codex and repeat start-checks.")
    options = [STOP]
    if others or not names:
        lines.append("Not every failure names a test, so nothing can be left out. The run can only stop here.")
        return Question("starting-check-failed", "\n".join(lines), options)
    options += [f"skip {name}" for name in names]
    lines.append("Each test needs its own answer. A skipped test is left out of every check of this run and is always reported as not run.")
    if any(not name.partition("::")[0].endswith(".py") for name in names):
        lines.append("Tests in one file with the same full name count as one test and are skipped together.")
    fixing = {name: task for task, tests in plan.fixes_tests.items() for name in tests}
    for name in names:
        if name in fixing:
            options.append(f"expect-fix {name}")
            lines.append(f"The plan gives {name} to {fixing[name]}. With expect-fix it runs in every check, and the run cannot pass until it passes.")
    return Question("starting-check-failed", "\n".join(lines), options, names)


def _end_of_log(run: Run, number: int) -> str:
    return krun_env.read_in(run.dir, f"results/{number}.log").decode("utf-8", "replace")[-_SHOWN:].rstrip()


def _run_scan(run: Run, root: Path, command: str | None, notes: list[str]) -> Question | None:
    """Try the project's own security scan. ``startingCheck.scan`` gets what came of it.

    ``failed`` means that it ran and did not end with 0. Kata cannot tell a finding from a scanner that the sandbox stops.
    """
    setting, check = krun_record.config(run).get("securityScan", "when-available"), run.record["startingCheck"]
    if setting == "off":
        check["scan"] = "not configured"
        notes.append("securityScan is off in kata.config, so no security scan ran.")
        return None
    why = "no scan command was given"
    if command and command.strip():
        check["scan"], why = _scan(run, root, command, notes)
    else:
        check["scan"] = "not done"
    if check["scan"] == "passed":
        return None
    if setting != "required":
        notes.append(f"The security scan: {check['scan']}, because {why}. securityScan is {setting}, so the run goes on, and the closeout report says so.")
        return None
    text = (
        f"kata.config requires a security scan, but there is no clean one: {why}.\n"
        "Stop here, or change securityScan in kata.config to when-available or off, record that with choice accept-inputs, and repeat start-checks."
    )
    return Question("scan-required", text, (STOP, "change securityScan in kata.config"), ("securityScan",))


def _scan(run: Run, root: Path, command: str, notes: list[str]) -> tuple[str, str]:
    """Run the scan confined and store it as a result of level ``scan``. Returns its state and the reason for it."""
    env = krun_env.check_env(run.record, root, None, environ=run.deps.environ)
    argv = krun_env.wrap(command, None, run.deps.os_name)
    done = krun_sandbox.confined(run, root, argv, env, krun_checks.TIMEOUT, deps=run.deps, notes=notes)
    if done.timed_out:
        state, why = "not done", "it took too long"
    elif done.exit in _NOT_STARTED:
        state, why = "not done", f"it could not be started (exit code {done.exit})"
    else:
        state, why = ("failed", f"it ended with exit code {done.exit}") if done.exit else ("passed", "")
    entry = {"level": "scan", "command": command, "exit": done.exit, "timedOut": done.timed_out, "state": state,
             "profile": run.record["sandbox"]["profile"], "holds": run.record["sandbox"]["holds"]}
    number = krun_record.add_result(run, entry, f"{done.out}{done.err}")
    return state, f"{why}. Its output is in {run.dir / 'results' / f'{number}.log'}" if why else ""


# --------------------------------------------------------------------------- #
# What a commit needs, whenever Codex builds (L22, L25, L27)
# --------------------------------------------------------------------------- #


def _check_commits(run: Run, plan: Plan, notes: list[str]) -> Question | None:
    """The hooks profile, signing and the commit hooks, in a throwaway worktree of the starting commit that no test has touched."""
    if edited := _edited_hooks(run, plan):
        notes.append(f"The plan edits project hooks: {', '.join(edited)}. The starting version of each is used for the whole run.")
    with krun_worktree.throwaway(run, "signing and hooks", run.record["start"]["commit"]) as root:
        _refuse_unnormalized(run, root)
        krun_sandbox.ensure_proved(run, root, notes=notes)
        if found := _check_signing(run, root, notes):
            return found
        entries = krun_hooks.test_hooks(run, plan, root)
    if missing := sorted({kind for entry in entries for kind in entry["noSample"]}):
        notes.append(f"The project has no file yet to test the hooks with for: {', '.join(missing)}.")
    questions = [krun_hooks.skip_question(run, entry) for entry in entries if entry["state"] in ("failed", "not tested")]
    if not questions:
        return None
    options = dict.fromkeys(option for question in questions for option in question.options)
    return Question(questions[0].code, "\n\n".join(question.text for question in questions), options,
                    [name for question in questions for name in question.items])


def _refuse_unnormalized(run: Run, root: Path) -> None:
    """A file whose attributes say that Git stores it differently counts as changed in every fresh worktree."""
    commit = run.record["start"]["commit"]
    if files := git(run.repo, "diff-tree", "-r", "--name-only", "-z", commit, krun_checks.tree_of(run, root)).out.split("\0")[:-1]:
        raise Refusal("not-normalized", f"Git would store these files differently from how they are committed, because of .gitattributes: {', '.join(files)}. "
                      "Every commit of the run would hold them. The operator commits them once: git add --renormalize . && git commit", files)


def _edited_hooks(run: Run, plan: Plan) -> list[str]:
    """The hook files of the project that the plan gives to a task. ``plan_conflicts`` has refused everything else there."""
    folder, files = run.record["hooksAtStart"]["folder"], run.record["hooksAtStart"]["files"]
    if folder is None or os.path.isabs(folder):
        return []
    owned = [entry.rstrip("/") for entries in plan.ownership.values() for entry in entries]
    inside = {entry for entry in owned if entry.casefold().startswith(f"{folder}/".casefold())}
    below = {f"{folder}/{rel}" for rel in files if any(f"{folder}/{rel}".casefold().startswith(f"{entry}/".casefold()) for entry in owned)}
    return sorted(inside | below)


def _check_signing(run: Run, root: Path, notes: list[str]) -> Question | None:
    """Sign one commit on no branch, when the project's settings sign commits. Signing is never switched off without an answer."""
    check = run.record["startingCheck"]
    if not _signs(run, root):
        check["signing"] = "off"
        return None
    if _chosen(run, "unsigned"):
        check["signing"] = "unsigned"
        notes.append("Commits on this run's branches are unsigned, as the operator chose.")
        return None
    done = _commit(run, root, check=False)
    if done.exit == 0:
        git(run.repo, "switch", "-q", "--detach", run.record["start"]["commit"], worktree=root)  # what the hooks see
        check["signing"] = "works"
        return None
    _commit(run, root, "--no-gpg-sign")  # a commit that cannot be made at all is refused here, and is no question about signing
    why = f"it took longer than {SIGN_WAIT:g} seconds, perhaps because it waits for a passphrase" if done.timed_out else _reason(done)
    text = (
        f"The project's Git settings sign every commit, but signing a test commit did not work: {why}.\n"
        "Stop here, or allow unsigned commits on the branches of this run. Your Git settings stay as they are. "
        "If you put signing in order instead, start-checks finds that when it is repeated."
    )
    return Question("signing-failed", text, (STOP, "allow unsigned commits on this run's branches"), ("commit.gpgsign",))


def _signs(run: Run, root: Path) -> bool:
    done = git(run.repo, "config", "--type=bool", "--get", "commit.gpgsign", worktree=root, check=False)
    if done.exit not in (0, 1):  # 1: not set
        raise Refusal("bad-git-setting", "the Git setting commit.gpgsign is neither true nor false", ("commit.gpgsign",))
    return done.out.strip() == "true"


def _commit(run: Run, root: Path, *options: str, check: bool = True) -> krun_env.Completed:
    message = "chore: test commit signing"
    return git(run.repo, "commit", "-q", "--allow-empty", *options, "-m", message, worktree=root, check=check, timeout=SIGN_WAIT)


def _reason(done: krun_env.Completed) -> str:
    """The first lines of what Git and the signing program say."""
    lines = [line for line in done.err.splitlines() if line.strip()]
    return "; ".join(lines[:5]) or f"exit code {done.exit}"
