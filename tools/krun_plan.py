"""krun_plan.py - the frozen plan, read from its commit.

``load_plan`` reads the plan with ``git show``, never from a file in a worktree, so a worker cannot change
its own check (DESIGN L8). ``parse_plan`` is for the frozen plan in ``<main>`` at ``start-checks`` and for the
copy in ``<run>/inputs/``. Both refuse anything doubtful, and never leave a name out silently.

Contract: DESIGN L8, L10 (task names), L43 (runners and test ids).
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import yaml

import krun_git
from krun_env import Refusal


@dataclass(frozen=True)
class Plan:
    """The front matter of one frozen plan.

    Every mapping has an entry for every task, empty when the plan says nothing. ``tasks`` is in plan
    order. ``sha256`` is the hash of the whole file, with line endings as Git stores them (AM-92).

    - ``ownership``: task to paths with forward slashes. An entry is a file, or a folder with everything in it.
    - ``depends_on``: task to tasks. ``builds_against``: task to ``"<contract>@<hash>"``.
    - ``verify``: task to entries, each ``{"runner": id, "args": [text]}``, ``{"command": text}`` or ``{"documents": [path]}``.
    - ``build_outputs``: task to paths. ``fixes_tests``: task to test ids. ``installs``: the tasks that install.
    """

    path: str
    commit: str | None
    sha256: str
    tasks: tuple[str, ...]
    ownership: dict[str, list[str]]
    depends_on: dict[str, list[str]]
    builds_against: dict[str, list[str]]
    verify: dict[str, list[dict]]
    build_outputs: dict[str, list[str]]
    fixes_tests: dict[str, list[str]]
    installs: frozenset[str]


_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_FRONT_MATTER = re.compile(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
_TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_EDGE = re.compile(r"[A-Za-z0-9._-]+@[0-9a-f]{8,64}")


def is_task_id(name: object) -> bool:
    """True when ``name`` can be a task: part of a branch name and the name of a folder (L10).

    ``integration`` and ``<task>-attempt<n>`` are the names of other worktrees of the run.
    """
    return (
        isinstance(name, str)
        and _TASK_ID.fullmatch(name) is not None
        and ".." not in name
        and not name.lower().endswith((".", ".lock"))
        and name.lower() != "integration"
        and re.search(r"-attempt\d+\Z", name.lower()) is None
    )


def load_plan(repo: str | os.PathLike[str], commit: str, path: str, *, codex_builds: bool = False) -> Plan:
    """The plan ``path`` as ``commit`` holds it. ``commit`` is a full commit id, never a branch.

    ``codex_builds`` also refuses a plan with a task that has no ``verify`` entry.
    """
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise Refusal("bad-commit", f"{commit!r} is not a full commit id", (str(commit),))
    name = _relative(path, "the plan's path")
    done = krun_git.git(repo, "show", f"{commit}:{name}", check=False)
    if done.exit != 0:
        raise Refusal("plan-missing", f"commit {commit} holds no plan {name}", (name,))
    return parse_plan(done.out, name, commit, codex_builds=codex_builds)


def join(earlier: Sequence[Plan], current: Plan) -> Plan:
    """``current`` with the tasks of the ``earlier`` sprints of its run before its own (L6). No task id is used twice in a run."""
    plans = [*earlier, current]

    def together(field: str) -> dict:
        return {task: value for plan in plans for task, value in getattr(plan, field).items()}
    return replace(
        current, tasks=tuple(task for plan in plans for task in plan.tasks), installs=frozenset().union(*(plan.installs for plan in plans)),
        **{field: together(field) for field in ("ownership", "depends_on", "builds_against", "verify", "build_outputs", "fixes_tests")},
    )


def load_all(repo: str | os.PathLike[str], known: Iterable[Mapping], *, codex_builds: bool = False) -> list[Plan]:
    """The plans of ``known``, each ``{path, commit, sha256}`` as the run record has them, from their commits."""
    return [load_plan(repo, one["commit"], one["path"], codex_builds=codex_builds) for one in known]


def parse_plan(text: str, path: str, commit: str | None = None, *, codex_builds: bool = False) -> Plan:
    """Read a frozen plan from its text, which was decoded as UTF-8 with its line ends unchanged."""
    fields = _front_matter(text)
    status = str(fields.get("status") or "").split()
    if not status or status[0].casefold() != "frozen":
        raise Refusal("plan-not-frozen", f"the plan {path} is not frozen", (path,))
    owned = fields.get("ownership")
    if not isinstance(owned, dict) or not owned:
        raise _bad("ownership must name every task with its files")
    tasks = _task_ids(owned)
    ownership = {task: [_relative(entry, f"ownership of {task}") for entry in _texts(owned[task], f"ownership of {task}")]
                 for task in tasks}
    _refuse_overlap(ownership)
    _refuse_unknown_waves(fields.get("waves"), tasks)
    depends_on = _per_task(fields, "depends_on", tasks)
    _refuse_unknown(tasks, (name for names in depends_on.values() for name in names), "depends_on")
    _refuse_cycle(depends_on)
    builds_against = _per_task(fields, "builds_against", tasks)
    for task, edges in builds_against.items():
        for edge in edges:
            if not _EDGE.fullmatch(edge):
                raise _bad(f"builds_against of {task}: {edge!r} is not '<contract>@<hash>'", task)
    verify = {task: [_check(entry, task) for entry in entries]
              for task, entries in _per_task(fields, "verify", tasks, texts=False).items()}
    if codex_builds and (without := [task for task in tasks if not verify[task]]):
        raise _bad(f"verify is required for every task when Codex builds; missing for {', '.join(without)}", *without)
    outputs = _per_task(fields, "build_outputs", tasks)
    fixes = _per_task(fields, "fixes_tests", tasks)
    _refuse_twice([test for tests in fixes.values() for test in tests], "fixes_tests names a test twice")
    installs = _texts(fields.get("installs"), "installs")
    _refuse_unknown(tasks, installs, "installs")
    return Plan(
        path=path,
        commit=commit,
        sha256=hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8", "surrogateescape")).hexdigest(),
        tasks=tasks,
        ownership=ownership,
        depends_on=depends_on,
        builds_against=builds_against,
        verify=verify,
        build_outputs={task: [_relative(entry, f"build_outputs of {task}") for entry in entries]
                       for task, entries in outputs.items()},
        fixes_tests=fixes,
        installs=frozenset(installs),
    )


# --------------------------------------------------------------------------- #
# The parts of the front matter
# --------------------------------------------------------------------------- #


def _bad(message: str, *items: str) -> Refusal:
    return Refusal("plan-invalid", f"the plan cannot be used: {message}", items)


class _Loader(yaml.SafeLoader):
    """YAML that refuses a key given twice, which would otherwise drop the first value silently."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, object]:
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise yaml.constructor.ConstructorError(None, None, f"the key {key.value!r} is given twice", key.start_mark)
                seen.add(key.value)
        return super().construct_mapping(node, deep)


def _front_matter(text: str) -> dict:
    found = _FRONT_MATTER.match(text.removeprefix("\ufeff").replace("\r\n", "\n"))
    if found is None:
        raise _bad("it has no front matter")
    try:
        fields = yaml.load(found[1], Loader=_Loader)  # a SafeLoader: it makes only plain values
    except yaml.YAMLError as error:
        raise _bad(f"its front matter is not valid YAML: {error}") from error
    if not isinstance(fields, dict):
        raise _bad("its front matter is not a mapping")
    return fields


def _task_ids(owned: dict) -> tuple[str, ...]:
    for name in owned:
        if not is_task_id(name):
            raise _bad(f"{name!r} cannot be the name of a task", str(name))
    _refuse_twice([name.casefold() for name in owned], "two tasks differ only in letter case")
    return tuple(owned)


def _texts(value: object, what: str) -> list[str]:
    """A list of non-empty texts. Nothing at all counts as an empty list."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(entry, str) and entry.strip() for entry in value):
        raise _bad(f"{what} must be a list of texts")
    return value


def _per_task(fields: dict, field: str, tasks: tuple[str, ...], *, texts: bool = True) -> dict[str, list]:
    """One field that maps tasks to lists, with an entry for every task."""
    given = fields.get(field)
    if given is None:
        given = {}
    if not isinstance(given, dict):
        raise _bad(f"{field} must map tasks to lists")
    _refuse_unknown(tasks, given, field)
    found: dict[str, list] = {}
    for task in tasks:
        value = given.get(task)
        if texts:
            found[task] = _texts(value, f"{field} of {task}")
        elif value is None or isinstance(value, list):
            found[task] = value or []
        else:
            raise _bad(f"{field} of {task} must be a list", task)
    return found


def _check(entry: object, task: str) -> dict:
    """One ``verify`` entry: a declared runner with arguments, a command, or documents that Kata reads itself."""
    if not isinstance(entry, dict) or sum(kind in entry for kind in ("runner", "command", "documents")) != 1:
        raise _bad(f"each verify entry of {task} names either a runner, a command or documents", task)
    if unknown := sorted(str(key) for key in set(entry) - ({"runner", "args"} if "runner" in entry else {"command", "documents"})):
        raise _bad(f"a verify entry of {task} has unknown fields: {', '.join(unknown)}", task)
    if "documents" in entry:
        paths = _texts(entry["documents"], f"documents of a verify entry of {task}")
        if not paths:
            raise _bad(f"documents of a verify entry of {task} names none", task)
        return {"documents": [_relative(path, f"documents of {task}") for path in paths]}
    what = "runner" if "runner" in entry else "command"
    if not isinstance(entry[what], str) or not entry[what].strip():
        raise _bad(f"the {what} of a verify entry of {task} must be a text", task)
    if what == "command":
        return {"command": entry["command"]}
    return {"runner": entry["runner"], "args": _texts(entry.get("args"), f"args of a verify entry of {task}")}


def _relative(entry: str, what: str) -> str:
    """A path below the project with forward slashes. A closing slash stays."""
    parts = [part for part in entry.split("/") if part not in ("", ".")]
    if (
        not parts or ".." in parts or entry.startswith("/") or "\\" in entry or "\0" in entry or "*" in entry
        or re.match(r"[A-Za-z]:", entry)
    ):
        raise _bad(f"{what}: {entry!r} is not a plain path below the project", entry)
    return "/".join(parts) + ("/" if entry.endswith("/") else "")


def _refuse_unknown(tasks: tuple[str, ...], names: Iterable[object], where: str) -> None:
    if unknown := sorted({str(name) for name in names if name not in tasks}):
        raise _bad(f"{where} names tasks that own nothing in this plan: {', '.join(unknown)}", *unknown)


def _refuse_unknown_waves(waves: object, tasks: tuple[str, ...]) -> None:
    if waves is None:
        return
    if not isinstance(waves, dict):
        raise _bad("waves must map each wave to its tasks")
    for wave, names in waves.items():
        _refuse_unknown(tasks, _texts(names, f"wave {wave}"), "waves")


def _refuse_twice(names: list[str], message: str) -> None:
    if twice := sorted({name for name in names if names.count(name) > 1}):
        raise _bad(f"{message}: {', '.join(twice)}", *twice)


def _refuse_overlap(ownership: dict[str, list[str]]) -> None:
    """Refuse when two tasks own the same path, or one owns a folder above another's path.

    Letter case does not count, because some file systems ignore it.
    """
    owner: dict[tuple[str, ...], str] = {}
    entries = [(tuple(entry.rstrip("/").casefold().split("/")), entry, task)
               for task, paths in ownership.items() for entry in paths]
    for parts, _, task in entries:
        owner.setdefault(parts, task)
    for parts, entry, task in entries:
        for count in range(1, len(parts) + 1):
            other = owner.get(parts[:count], task)
            if other != task:
                raise _bad(f"{entry} belongs to {other} and to {task}", entry)


def _refuse_cycle(depends_on: dict[str, list[str]]) -> None:
    left = dict(depends_on)
    while ready := [task for task, needs in left.items() if not any(need in left for need in needs)]:
        for task in ready:
            del left[task]
    if left:
        raise _bad(f"these tasks wait for each other: {', '.join(left)}", *left)
