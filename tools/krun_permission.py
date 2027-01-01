"""krun_permission.py - how a run may act: who approves, in what scope, and the one question before it starts.

- ``ways`` judges this session for every way to approve. ``preflight`` shows it before the operator chooses anything.
- ``look`` judges the session again during a run, and ``require`` refuses new work when the permission no longer fits.
- ``Launch`` puts everything that the operator decides at the start into one text with a hash.
- The scope of a run (paths, workers, budget, kind of work) is kept in the record apart from who approves and from ``attended``.

Kata changes no setting of the host and adds no sandbox of its own. What it only asks for, and does not hold, is called advisory.

Contract: .planning/specs/continuous-runs/DESIGN.md C2 to C6.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import threading
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import codex_session
import krun_env
import krun_record
from codex_session import FULL, FULL_ACCESS, UNKNOWN, WAYS, Limits, SessionInfo
from krun_env import Deps, Problem, Refusal
from krun_plan import Plan
from krun_record import Run

#: Seconds in which Codex has to say what the organization allows. It takes about 0.1.
LIMITS_WAIT = 30.0

#: The operations that start work or run code of the project. Everything that stops, saves or cleans up works without.
NEEDS_PERMISSION = ("start-checks", "task-start", "task-commit", "commit", "integration-check", "check", "install-packages")

REVIEWED_BY = {"automatic": "the host's automatic reviewer", "on-the-spot": "the operator", FULL: "nobody"}

WORK = ("code", "documents")

#: What no answer at the start covers.
ASKED_EACH_TIME = ("publishing (push, pull request, merge, release), a new dependency, credentials, deleting anything that the run did not make, sending data elsewhere, "
                   "a larger budget or scope, a conflict or failure that the plan does not settle")


# --------------------------------------------------------------------------- #
# The session and the host's limits (C2, C3)
# --------------------------------------------------------------------------- #


def session_info(host: str, deps: Deps) -> SessionInfo:
    """What Codex recorded about this session (L35). Claude Code has no such record."""
    if host != "codex":
        return SessionInfo()
    return codex_session.read_session(krun_record.session_id(host, deps.environ), deps.environ.get("CODEX_HOME") or deps.home / ".codex")


def read_limits(program: str, cwd: Path, env: Mapping[str, str], os_name: str) -> Limits:
    """Ask Codex for the limits that the organization set. Any doubt is an answer that was not read."""
    try:
        proc = subprocess.Popen([program, "app-server"], cwd=cwd, env=dict(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, **krun_env.group_kwargs(os_name))
    except OSError:
        return Limits()
    late = threading.Timer(LIMITS_WAIT, krun_env.stop_group, (proc, os_name))
    late.start()
    try:
        return _limits(_ask_codex(proc))
    except (OSError, ValueError):
        return Limits()
    finally:
        late.cancel()
        with suppress(OSError):
            proc.stdin.close()
        krun_env.stop_group(proc, os_name)
        proc.stdout.close()
        proc.wait()


def _ask_codex(proc: subprocess.Popen) -> object:
    """The ``result`` of ``configRequirements/read``, or None. It must be asked only after the first answer came."""
    def say(message: dict) -> None:
        proc.stdin.write(json.dumps(message).encode() + b"\n")
        proc.stdin.flush()

    say({"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "kata", "version": "1"}}})
    for line in proc.stdout:
        answer = json.loads(line)
        if not isinstance(answer, dict) or answer.get("id") not in (1, 2):
            continue
        if "result" not in answer:
            return None
        if answer["id"] == 2:
            return answer["result"]
        say({"method": "initialized"})
        say({"id": 2, "method": "configRequirements/read"})
    return None


def _limits(result: object) -> Limits:
    if not isinstance(result, dict) or "requirements" not in result:
        return Limits()
    given = result["requirements"]
    if given is None:
        return Limits(True)
    if not isinstance(given, dict):
        return Limits()
    policies, modes, profiles = (given.get(name) for name in ("allowedApprovalPolicies", "allowedSandboxModes", "allowedPermissionProfiles"))
    if not all(value is None or isinstance(value, list) for value in (policies, modes)) or not isinstance(profiles, (dict, type(None))):
        return Limits()
    forbidden = (
        ("approval policy never", policies is not None and "never" not in policies),
        ("sandbox mode danger-full-access", modes is not None and FULL_ACCESS not in modes),
        ("permission profile :danger-full-access", profiles is not None and profiles.get(f":{FULL_ACCESS}") is not True),
    )
    return Limits(True, tuple(name for name, holds in forbidden if holds))


def limits_for(info: SessionInfo, record: Mapping, common: Path, deps: Deps) -> Limits | None:
    """The limits, but only when the session has Full Access. Nothing else depends on them."""
    if (info.approval_policy, info.sandbox_mode) != ("never", FULL_ACCESS):
        return None
    import krun_sandbox  # here, because it also serves modules that this one is imported by

    asker = SimpleNamespace(record=record, common=common)
    try:
        program = krun_sandbox._codex(asker, deps)
    except Refusal:
        return Limits()
    return read_limits(program, common, krun_sandbox._codex_env(asker, deps), deps.os_name)


def sandbox_required(config: Mapping) -> bool:
    preflight = config.get("preflight")
    return isinstance(preflight, dict) and bool(preflight.get("sandbox_required"))


def judge(host: str, way: str, attended: bool, info: SessionInfo, limits: Limits | None, config: Mapping) -> tuple[str, list[Problem]]:
    """``approval_status`` for this host and project."""
    if way == FULL and host != "codex":
        return "operator-stated", [Problem("full-access-on-claude", "full-access is for a run that Codex conducts. On Claude Code use automatic: its own permission "
                                           "mode decides what is asked.", ("approval",))]
    return codex_session.approval_status(way, attended, info, limits, sandbox_required=sandbox_required(config))


def ways(host: str, info: SessionInfo, limits: Limits | None, config: Mapping) -> list[dict]:
    """Every way to approve, attended and unattended, with what stands against it in this session."""
    found = []
    for way in WAYS:
        for attended in (True, False):
            status, problems = judge(host, way, attended, info, limits, config)
            found.append({"approval": way, "attended": attended, "compatible": not problems, "checked": status == "matches", "reviewedBy": REVIEWED_BY[way],
                          "problems": [{"code": one.code, "message": one.message} for one in problems]})
    return found


def entry(way: str, status: str, info: SessionInfo) -> dict:
    """``approval`` of the run record."""
    return {"chosen": way, "policy": info.approval_policy, "reviewer": info.approval_reviewer, "sandboxMode": info.sandbox_mode, "network": info.network,
            "files": [list(rule) for rule in info.files], "otherRules": info.other_rules, "ownProfile": info.own_profile, "status": status}


# --------------------------------------------------------------------------- #
# During the run (C6)
# --------------------------------------------------------------------------- #


def look(run: Run) -> dict:
    """What was chosen, what the session has now, and whether that still fits. ``shown`` binds the settings that the operator hears of."""
    return _look(run)[0]


def _look(run: Run) -> tuple[dict, SessionInfo, Limits | None]:
    chosen, host = run.record["approval"], run.record["host"]
    info = session_info(host, run.deps)
    limits = limits_for(info, run.record, run.common, run.deps)
    now = {"policy": info.approval_policy, "reviewer": info.approval_reviewer, "sandboxMode": info.sandbox_mode, "network": info.network}
    problems: list[Problem] = []
    if host == "codex" and chosen["chosen"]:
        problems = judge(host, chosen["chosen"], run.record["attended"], info, limits, krun_record.config(run))[1]
        if chosen["chosen"] != FULL and info.sandbox_mode == FULL_ACCESS != chosen["sandboxMode"]:
            problems.append(Problem("sandbox-opened", "The session has no sandbox now. It had one, or Kata could not read it, when this was decided.", ("sandbox_mode",)))
    seen = {"chosen": chosen["chosen"], "reviewedBy": REVIEWED_BY.get(chosen["chosen"]), "then": {name: chosen.get(name, UNKNOWN) for name in now}, "now": now,
            "fits": not problems, "problems": [{"code": one.code, "message": one.message} for one in problems], "shown": _hash([run.dir.name, run.session, now])}
    return seen, info, limits


def require(run: Run) -> None:
    """Refuse new work when the permission of the run no longer fits the session."""
    seen = look(run)
    if seen["fits"]:
        return
    raise Refusal("permission-changed", f"{' '.join(one['message'] for one in seen['problems'])} {_way_on(seen)}", [one["code"] for one in seen["problems"]])


def _way_on(seen: Mapping) -> str:
    return (f"The run was started with {seen['chosen']}. Nothing new starts until the operator switches the chat back, or accepts another way: "
            f"krun choice --kind permission --name automatic|on-the-spot --shown {seen['shown']} --answer \"<the operator's own words>\". "
            "Stopping, saving, sweeping and closing still work.")


def step(seen: Mapping) -> list[str]:
    """The first step of ``status`` and ``resume`` when the permission no longer fits."""
    return [] if seen["fits"] else [f"Show the operator: {' '.join(one['message'] for one in seen['problems'])} {_way_on(seen)}"]


def accept(run: Run, way: str | None, shown: str | None) -> None:
    """Take over the session's settings with another way to approve, as the operator decided. Never to Full Access."""
    if way not in ("automatic", "on-the-spot"):
        raise Refusal("needs-new-launch", "a run never changes to full-access. Close it and begin again with that, or name automatic or on-the-spot", (str(way),))
    seen, info, limits = _look(run)
    if shown != seen["shown"]:
        raise Refusal("not-shown", f"the session's settings are not the ones that the operator saw. Now: {json.dumps(seen['now'])}. Show them, then give --shown {seen['shown']}", (seen["shown"],))
    status, problems = judge(run.record["host"], way, run.record["attended"], info, limits, krun_record.config(run))
    if problems:
        raise Refusal(problems[0].code, " ".join(one.message for one in problems), [item for one in problems for item in one.items])
    run.record["approval"] = {**run.record["approval"], **entry(way, status, info)}


# --------------------------------------------------------------------------- #
# The scope (C5)
# --------------------------------------------------------------------------- #


def scope_from(args: object, host: str) -> dict:
    """``scope`` of the record from the options of ``begin``. Empty values mean that nothing was set."""
    from krun_plan import _relative
    from krun_worktree import CODEX_SLOTS

    paths = [_relative(path, "--path") for path in args.path or ()]
    if args.workers is not None and (args.workers < 1 or (host == "codex" and args.workers > CODEX_SLOTS)):
        raise Refusal("bad-arguments", f"--workers is a number from 1{f' to {CODEX_SLOTS}' if host == 'codex' else ''}", ("--workers",))
    for name, value in (("--max-tasks", args.max_tasks), ("--max-hours", args.max_hours)):
        if value is not None and not 0 < value < math.inf:
            raise Refusal("bad-arguments", f"{name} must be more than 0", (name,))
    if args.work == "documents" and host != "codex":
        raise Refusal("documents-on-claude", "--work documents is for a run that Codex conducts. On Claude Code the plan's verify commands decide what runs", ("--work",))
    return {"paths": paths, "workers": args.workers or (CODEX_SLOTS if host == "codex" else None), "maxTasks": args.max_tasks, "maxHours": args.max_hours, "work": args.work}


def scope(run: Run) -> dict:
    """A run that an older Kata began has none."""
    return run.record.get("scope") or {}


def writes_documents(run: Run) -> bool:
    return scope(run).get("work") == "documents"


def used(run: Run) -> dict:
    """How much of the budget is gone. Kata cannot read what a session costs."""
    started = datetime.fromisoformat(run.record["sessions"][0]["from"])
    return {"tasks": sum(len(task["attempts"]) for task in run.record["tasks"].values()), "hours": round((run.deps.now() - started).total_seconds() / 3600, 2)}


def require_budget(run: Run, *, new_attempt: bool) -> None:
    """Refuse a start that the budget does not cover. Work that runs already is not stopped."""
    limit, gone = scope(run), used(run)
    spent = [f"{gone['tasks']} of {limit['maxTasks']} task starts"] if new_attempt and limit.get("maxTasks") and gone["tasks"] >= limit["maxTasks"] else []
    spent += [f"{gone['hours']:g} of {limit['maxHours']:g} hours"] if limit.get("maxHours") and gone["hours"] >= limit["maxHours"] else []
    if spent:
        raise Refusal("budget-used", f"the budget of this run is used up: {', '.join(spent)}. Ask the operator for more, then krun choice --kind budget "
                      "--name tasks=<new total> or hours=<new total>. Otherwise finish what runs, and close", spent)


def extend(run: Run, name: str | None) -> None:
    """``tasks=<n>`` or ``hours=<n>``: a new total, never below what is used."""
    what, _, number = str(name).partition("=")
    place = {"tasks": ("maxTasks", int), "hours": ("maxHours", float)}.get(what)
    try:
        total = place[1](number)
        good = used(run)[what] < total < math.inf
    except (TypeError, ValueError):
        good = False
    if not good:
        raise Refusal("bad-choice", "a budget is tasks=<new total> or hours=<new total>, and more than is used already", (str(name),))
    run.record["scope"] = {**scope(run), place[0]: total}


def refuse_outside(run: Run, plan: Plan) -> None:
    """Every file of the plan must lie in the paths that the operator allowed."""
    allowed = [path.rstrip("/").split("/") for path in scope(run).get("paths") or ()]
    if not allowed:
        return
    outside = sorted(entry for owned in plan.ownership.values() for entry in owned
                     if not any(entry.rstrip("/").split("/")[: len(path)] == path for path in allowed))
    if outside:
        raise Refusal("outside-scope", f"the plan gives tasks files outside the paths of this run ({', '.join(scope(run)['paths'])}): {', '.join(outside)}. "
                      "Change the plan, or close this run and begin one with other paths", outside)


def workers(run: Run, usual: int) -> int:
    return min(scope(run).get("workers") or usual, usual)


def advisory(run: Run) -> list[str]:
    """What the run asks of its workers and cannot hold them to."""
    return _advisory(run.record["approval"]["sandboxMode"], scope(run).get("paths"), (run.record["pushBlock"] or {}).get("state") == "active")


def _advisory(mode: str, paths: Sequence[str] | None, push_block: bool) -> list[str]:
    found = []
    if mode == FULL_ACCESS:
        found.append("With Full Access a worker, test or hook can read, write and delete anywhere on this machine and use the network. "
                     f"Kata only refuses to commit files outside {'the allowed paths' if paths else 'the plan'}.")
    if not push_block:
        found.append("Nothing blocks a push by mistake.")
    return found


def brief(run: Run) -> dict:
    """What a worker is told about the limits of its work."""
    return {**scope(run), "advisory": advisory(run), "askedEachTime": ASKED_EACH_TIME}


def facts(run: Run) -> dict:
    return {**scope(run), "used": used(run), "advisory": advisory(run)}


# --------------------------------------------------------------------------- #
# The one question before the start (C4)
# --------------------------------------------------------------------------- #


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass
class Launch:
    """The lines of the one question. ``shown`` is the hash of what they say, without numbers that change by themselves."""

    seed: list
    lines: list[str] = field(default_factory=list)
    counted: list[str] = field(default_factory=list)

    def add(self, text: str, key: str | None = None) -> None:
        self.lines.append(text)
        self.counted.append(text if key is None else key)

    @property
    def shown(self) -> str:
        return _hash([self.seed, self.counted])

    @property
    def text(self) -> str:
        return "Start this run?\n" + "\n".join(f"- {line}" for line in self.lines)


def describe(launch: Launch, *, host: str, way: str, attended: bool, info: SessionInfo, scope: Mapping, config: Mapping, push_block: bool) -> None:
    """Add what the run may do, from the same facts that decide it."""
    modes = "" if host != "codex" else f" This session: {info.surface}, approval policy {info.approval_policy}, sandbox {info.sandbox_mode}, network {info.network}."
    who = {"automatic": "the host's automatic reviewer decides about requests", "on-the-spot": "you answer each request of the host",
           FULL: "nobody reviews anything and there is no sandbox"}[way]
    launch.add(f"Permission: {way}, {who}.{modes}")
    launch.add("You are there for questions." if attended else "Unattended: a question waits, and only its own task stops for it. No new exception is accepted.")
    paths = scope["paths"]
    launch.add(f"May change: {', '.join(paths) if paths else 'the files that the plan gives to its tasks'}, in worktrees of its own branch. Kata's plan, design and report files come on top.")
    launch.add("May read the project, build, test and make local commits. Network: " + (
        "as this session allows it." if way != FULL else "open. Workers are told to use it only for what the task needs."))
    for one in _advisory(info.sandbox_mode, paths, push_block):
        launch.add(f"Not enforced: {one}")
    limits = [f"{scope['maxTasks']} task starts" if scope["maxTasks"] else "", f"{scope['maxHours']:g} hours" if scope["maxHours"] else ""]
    budget = " and ".join(one for one in limits if one)
    most = f"At most {scope['workers']} workers at once" if scope["workers"] else "As many workers at once as the host allows"
    launch.add(f"{most}. Budget: {budget or 'none set'}. Kata cannot read what the session costs.")
    launch.add(_continuation(config))
    launch.add(_checks(scope["work"], config))
    launch.add(f"Asked each time, whatever you answer here: {ASKED_EACH_TIME}.")


def _continuation(config: Mapping) -> str:
    delivery = config.get("delivery")
    if isinstance(delivery, dict) and delivery.get("boundary") == "always-stop":
        return "Goes on by itself through every ready task, and stops after each sprint, as kata.config says."
    return ("Goes on by itself through every ready task, check, repair, evaluation and sprint until closeout. It stops only for a failure at the fix limit, a decision "
            "that is yours, a changed permission, a used-up budget or a security gate.")


def _checks(work: str, config: Mapping) -> str:
    scan = f"Security scan: {config.get('securityScan', 'when-available')}."
    hooks = "The project's commit hooks run, and one that fails stops its commit."
    if work == "documents":
        return f"Only documents: no project test, build or mutation proof runs. Kata checks sources, open uncertainties and links in each document. {scan} {hooks}"
    target = config.get("target")
    names = [str(runner.get("id")) for runner in config.get("testRunners") or () if isinstance(runner, dict)]
    gate = target.get("baselineGate") if isinstance(target, dict) else None
    return f"Tests: {', '.join(names) or gate or 'none declared in kata.config yet'}. {scan} {hooks}"
