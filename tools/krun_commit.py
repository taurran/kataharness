"""krun_commit.py - the only way by which work enters a branch of the run.

``op_task_commit`` commits what a worker made, ``op_commit`` the conductor's own documents, and ``op_record_commit``
registers a commit that Claude Code made with ordinary Git.

The tree that was tested is the tree that is committed. The files are hashed before and after their check and again
after the hooks, and the commit is built from that tree id (``git commit-tree``), not from whatever the index holds at
that moment. The commit object is examined while no branch names it yet. Only then does the branch move, in one step,
and only from the commit that the record names. So nothing that is refused has to be taken back out of the history.

The message lies in ``<run>/messages/`` and the record names tree and result before the branch moves. That lets
``krun_resume`` take over a commit whose operation was killed. After a refusal the stored message goes again.

Contract: DESIGN L16, L17, and L2, L7, L12, L13, L15, L18, L25, L26, L27, L32 where they speak of commits.
"""
from __future__ import annotations

import copy
import json
import os
import re
import unicodedata
from argparse import Namespace
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import krun_checks
import krun_env
import krun_fingerprint
import krun_hooks
import krun_permission
import krun_plan
import krun_record
import krun_resume
import krun_worktree as kw
from git_guard import protected_branches
from krun_env import OpResult, Question, Refusal, read_in, remove_in, write_in
from krun_git import git, match_worktree, scan_nested, submodule_files
from krun_hooks import HookResult
from krun_plan import Plan
from krun_record import BadMove, Run, move

#: The steps from the check to the hooks run so often at most (L16).
PASSES = 3

#: The trailers of each kind (L17). Kata writes the first two, and ``Kata-Attempt``, itself.
TRAILERS: Mapping[str, tuple[str, ...]] = {
    "task": ("Kata-Run", "Kata-Kind", "Kata-Attempt"),
    "freeze": ("Kata-Run", "Kata-Kind"),
    "contract": ("Kata-Run", "Kata-Kind", "Kata-Supersede", "Kata-Invalidated"),
    "closeout": ("Kata-Run", "Kata-Kind"),
}

#: These stay in the operator's checkout (L17). ``.kata`` is Kata's own folder.
_NEVER = ("INTENT.md", "kata.config", ".kata")

_NOTES = r"(?:DEFERRED\.md|ASSUMPTIONS\.md|LESSONS-LEARNED\.md|validation-misses\.jsonl|recurrence-handled\.jsonl)"
_LEDGER = ".planning/telemetry-ledger.md"
#: The files of the conductor's three kinds (L17), as whole-path patterns. ``{run}`` is the run's id, ``{plan}`` the path of the plan,
#: ``{spec}`` its folder and ``{contract}`` the contract that ``Kata-Supersede`` names. ``_kind_files`` adds what a pattern cannot say.
FILES: Mapping[str, tuple[str, ...]] = {
    "freeze": (r"\.planning/specs/.+", r"\.planning/(?:ROADMAP|DECISIONS)\.md", r"CONTEXT\.md", r"docs/adr/.+",
               r"kata\.dependencies\.json", r"kata\.freeze-approval\.json", r"contracts/.+"),
    "contract": (r"contracts/{contract}/.+", r"{plan}"),
    "closeout": (r"\.planning/HANDOFF\.md", r"\.planning/specs/{run}/(?:CLOSEOUT|sprint-[0-9]+-report)\.md",
                 rf"(?:\.planning/|\.planning/specs/{{run}}/|{{spec}}/)?{_NOTES}",
                 r"\.planning/specs/recurrence-hardening/PROPOSAL-[^/]*\.md", re.escape(_LEDGER)),
}
#: What makes a new project's package importable before the first task (L17, "package seeds"). Lockfiles count too.
_SEEDS = frozenset({
    "pyproject.toml", "setup.py", "setup.cfg", ".python-version", "__init__.py", "py.typed", "package.json", "tsconfig.json",
    "pnpm-workspace.yaml", "Cargo.toml", "go.mod",
})
#: The same as ``FILES["freeze"]``, for whoever put a document elsewhere.
_FREEZE_PLACES = (". The design and the plan belong in .planning/specs/<name>/, the decisions in .planning/DECISIONS.md, the glossary in CONTEXT.md, "
                  "decision records in docs/adr/, contracts in contracts/. In a run with set paths, contracts and package files must lie in those; a documents run has none")
_KATA_LINES = (".kata", ".kata/", "/.kata", "/.kata/")
_SUPERSEDE = re.compile(r"([A-Za-z0-9._-]+)@([0-9a-f]{8,64})")
#: The folder with the installed copy of Kata, or its checkout.
_SET = Path(__file__).resolve().parents[1]
_FULL_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TRAILER_LIKE = re.compile(r"[A-Za-z][A-Za-z0-9-]*: \S.*|[ \t]+\S.*")


class _CheckFailed(Exception):
    """The task's own check did not pass. That is no refusal: it leaves with exit 1."""

    def __init__(self, result: krun_checks.CheckResult) -> None:
        super().__init__(result.verdict)
        self.result = result


class _HookFailed(Exception):
    """A hook blocks the commit. The caller decides whether that is a question."""

    def __init__(self, entry: dict, notes: Iterable[str]) -> None:
        super().__init__(entry["hook"])
        self.entry = entry
        self.notes = tuple(notes)

    def question(self, run: krun_record.Run) -> Question:
        """The question about the hook, with what is known about its sandbox."""
        asked = krun_hooks.skip_question(run, self.entry)
        return Question(asked.code, "\n".join([asked.text, *self.notes]), asked.options, asked.items)


# --------------------------------------------------------------------------- #
# The message and its trailers (L16, L17)
# --------------------------------------------------------------------------- #


def _own_trailers(run: Run, kind: str, attempt: str | None) -> dict[str, str]:
    """The trailers whose value Kata knows by itself."""
    return {"Kata-Run": run.dir.name, "Kata-Kind": kind, **({"Kata-Attempt": attempt} if attempt else {})}


def _read_trailers(run: Run, kind: str, text: str, attempt: str | None) -> dict[str, list[str]]:
    """The ``Kata-*`` trailers of a message, or a refusal when one is misplaced, foreign to this kind or untrue."""
    found = krun_resume.Commit((), "", text).trailers
    lines = krun_hooks._kata_lines(text.encode("utf-8", "surrogateescape"))
    if len(lines) != sum(len(values) for values in found.values()):
        raise Refusal("bad-trailer", "every Kata-* line belongs in the last paragraph of the message, written as 'Kata-Name: value'", lines)
    own = _own_trailers(run, kind, attempt)
    for name, values in found.items():
        if name not in TRAILERS[kind]:
            mixed = any(name in names for names in TRAILERS.values())
            raise Refusal("mixed-kinds" if mixed else "wrong-trailer", f"{name} does not belong to a {kind} commit", (name,))
        if name in own and values != [own[name]]:
            raise Refusal("mixed-kinds" if name == "Kata-Kind" else "wrong-trailer",
                          f"{name} is {', '.join(values)}, but this is {own[name]}", (name,))
    return found


def _compose(run: Run, kind: str, text: object, attempt: str | None = None) -> tuple[bytes, dict[str, list[str]]]:
    """The whole message with its trailers at the end. The conductor's text stays as it is."""
    try:
        text = text.encode("utf-8").decode("utf-8").replace("\r\n", "\n")
    except (AttributeError, UnicodeError):
        raise Refusal("bad-message", "the message must be text") from None
    given = _read_trailers(run, kind, text, attempt)
    head, gap, last = text.rstrip().rpartition("\n\n")
    kept = [line for line in last.split("\n") if not line.startswith("Kata-")]
    body = f"{head}{gap}{chr(10).join(kept)}".rstrip("\n")
    if not body.strip() or "\0" in body:
        raise Refusal("bad-message", "the message is empty or holds a null character")
    trailers = {name: [value] for name, value in _own_trailers(run, kind, attempt).items()}
    trailers.update({name: given[name] for name in TRAILERS[kind] if name in given and name not in trailers})
    # Trailers count only in the last paragraph, for Git too. So those of the conductor and of Kata share one.
    joined = gap and kept and all(_TRAILER_LIKE.fullmatch(line) for line in kept)
    lines = [f"{name}: {value}\n" for name, values in trailers.items() for value in values]
    return f"{body}{chr(10) if joined else chr(10) * 2}{''.join(lines)}".encode(), trailers


@contextmanager
def _stored(run: Run, message: bytes) -> Iterator[str]:
    """Keep the message in ``<run>/messages/`` and give the file's name. It goes again when no commit comes of it.

    ``resume`` takes over a commit only when its message lies there, so one that stayed would vouch for a commit
    that somebody makes by hand after the refusal.
    """
    folder = run.dir / "messages"
    known = os.listdir(folder) if folder.is_dir() else []
    name = f"{max([0, *(int(Path(one).stem) for one in known if Path(one).stem.isdigit())]) + 1}.txt"
    write_in(run.dir, f"messages/{name}", message, new=True)
    try:
        yield name
    except Exception:
        with suppress(OSError):
            remove_in(run.dir, f"messages/{name}")
        raise


# --------------------------------------------------------------------------- #
# What is in a worktree (L16 steps 1, 3 and 4)
# --------------------------------------------------------------------------- #


@dataclass
class _Work:
    """One worktree whose changes shall become one commit.

    ``files`` are the listed names. ``allowed`` says whether this commit may hold a path, ``near`` are the files and folders
    around those paths, where ignored files are looked for; None means everywhere. ``outputs`` are the build results that the plan declares.
    """

    run: Run
    kind: str
    path: Path
    branch: str
    parent: str
    files: tuple[str, ...]
    allowed: Callable[[str], bool]
    near: tuple[str, ...] | None = None
    outputs: tuple[str, ...] = ()
    base: dict[str, str] = field(init=False)
    left: set[str] = field(default_factory=set)  # ignored files that the check itself made. They do not stop the commit

    def __post_init__(self) -> None:
        self.base = kw._tree(self.run.repo, self.parent)
        self.links = self.run.record["packages"]["links"].get(str(self.path)) or {}

    def git(self, *args: str, **more) -> krun_env.Completed:
        return git(self.run.repo, *args, worktree=self.path, **more)

    def names(self, old: str, new: str) -> list[str]:
        """The paths in which two trees differ."""
        return _changed(self.run, old, new)

    # step 1

    def look(self) -> None:
        """Refuse a worktree in which Git or Kata could be led elsewhere."""
        if os.path.lexists(self.path / ".kata") and not kw._is_real_folder(self.path / ".kata"):
            raise Refusal("link-in-path", f"{self.path}/.kata is not a plain folder", (".kata",))
        submodules = kw._submodules(self.base)
        scan_nested(self.path, submodules)
        if inside := submodule_files(self.path, submodules):
            raise Refusal("submodule-changed", f"files inside a submodule are never committed: {', '.join(inside)}", inside)
        if kw._merging(self.run, self.path):
            raise Refusal("merge-unfinished", "a merge was stopped halfway in this worktree. Use resume")

    # what the files are now

    def tree(self) -> str:
        """The tree of the present files, the listed ignored ones included, spelled as they are on the disk."""
        renamed = self.renamed()
        extra = [name for name in self.files if name not in renamed.values()]
        return self._respelled(krun_checks.tree_of(self.run, self.path, extra), renamed)

    def renamed(self) -> dict[str, str]:
        """Each file of the base commit that the disk spells with other letter case, and how.

        A file system that ignores letter case hides such a rename from Git.
        """
        folders: dict[str, dict[str, str]] = {}

        def spelled(folder: str, name: str) -> str:
            """The name as the disk has it. A name that is there exactly, or not at all, comes back as it is."""
            if folder not in folders:
                there = os.listdir(self.path / folder) if kw._is_real_folder(self.path / folder) else []
                # Git writes composed characters, and some file systems hand out others for the same name.
                folders[folder] = {found: found for found in (unicodedata.normalize("NFC", one) for one in there)}
                folders[folder].update({found.casefold(): found for found in list(folders[folder]) if found.casefold() not in folders[folder]})
            wanted, known = unicodedata.normalize("NFC", name), folders[folder]
            if known.get(wanted) == wanted or not os.path.lexists(self.path / folder / name):
                return name
            return known.get(wanted.casefold(), name)

        found = {}
        for path in self.base:
            real = ""
            for part in path.split("/"):
                real = f"{real}/{spelled(real, part)}" if real else spelled("", part)
            if real != path:
                found[path] = real
        return found

    def _respelled(self, tree: str, renamed: Mapping[str, str]) -> str:
        if not renamed:
            return tree
        index = {"GIT_INDEX_FILE": str(self.run.dir / f"index-{self.run.deps.token(16)}")}
        try:
            self.git("read-tree", tree, env=index)
            entries = {}
            for line in kw._names(self.git("ls-files", "--stage", "-z", env=index).out):
                facts, _, name = line.partition("\t")
                entries[name] = facts.split(" ")[:2]
            gone = [f"0 {'0' * len(tree)}\t{old}\0" for old in renamed if old in entries]
            new = [f"{' '.join(entries[old])}\t{name}\0" for old, name in renamed.items() if old in entries and name not in entries]
            self.git("update-index", "-z", "--index-info", env=index, stdin="".join([*gone, *new]))
            return self.git("write-tree", env=index).out.strip()
        finally:
            Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)

    # steps 3 and 4

    def complete(self) -> str:
        """Refuse unless the listed files are exactly what changed, and all of it may be in this commit. Returns the tree."""
        staged, tree = self._staged(), self.tree()
        changed = set(self.names(self.parent, tree))
        _refuse_foreign(self.kind, changed | staged | set(self.files), self.allowed, self.links)
        if unlisted := sorted(changed - set(self.files)):
            raise Refusal("unlisted-file", f"changed, but not listed with --file: {', '.join(unlisted)}", unlisted)
        if same := sorted(set(self.files) - changed):
            hint = (". They are in the commit that the run starts from. Leave them out. A plan that is committed already needs no freeze commit"
                    if self.kind == "freeze" else "")
            raise Refusal("nothing-staged", f"listed, but nothing about them changed: {', '.join(same)}{hint}", same)
        if ignored := [name for name in self._ignored() if name not in self.left]:
            raise Refusal("ignored-file", "Git ignores these files, so they would be missing in the commit. List each with --file, let the plan "
                          f"declare it in build_outputs, or remove it: {', '.join(ignored)}", ignored)
        return tree

    def _staged(self) -> set[str]:
        """What the index already changes. A submodule that the base commit lacks is refused here: no file on the disk shows it."""
        fields = kw._names(self.git("diff-index", "--cached", "--raw", "--no-renames", "-z", self.parent).out)
        found = {name: facts.removeprefix(":").split(" ") for facts, name in zip(fields[::2], fields[1::2], strict=True)}
        _refuse_submodules(name for name, facts in found.items() if facts[1] == "160000")
        if unmerged := sorted(name for name, facts in found.items() if facts[4] == "U"):
            raise Refusal("unmerged-files", f"these files hold an unfinished merge: {', '.join(unmerged)}", unmerged)
        return set(found)

    def _ignored(self) -> list[str]:
        """Ignored files that could belong to this commit and that nobody listed or declared."""
        options = ("ls-files", "--others", "--ignored", "--exclude-standard", "-z")
        every = kw._names(self.git(*options, "--directory").out)
        extra = krun_record.config(self.run).get("rebuildable", [])

        def is_known(name: str) -> bool:
            return (name.split("/")[0] == ".kata" or name == "kata.graph.json" or name in self.links or name in self.files
                    or any(krun_hooks._covers(output, name) for output in self.outputs)
                    or krun_env.is_rebuildable(name, self.path, ignored=every, declared=self.outputs, extra=extra))

        found = set()
        for name in every:
            if is_known(name) or (self.near is not None and not any(kw._overlap(name, entry) for entry in self.near)):
                continue
            inside = kw._names(self.git(*options, "--", name).out) if name.endswith("/") else [name]
            found.update(one for one in inside if self.allowed(one) and not is_known(one))
        return sorted(found)

    # step 6

    def stage(self, tree: str) -> None:
        """Put exactly the listed files into the index, and refuse unless that gives ``tree``, which was tested."""
        renamed = self.renamed()
        self.git("read-tree", self.parent)
        replaced = [name for name in self.files if kw._is_real_folder(self.path / name)]  # a file or link that is a folder now
        if gone := [*renamed, *replaced]:  # Git would keep the old spelling otherwise, or take everything in the folder
            self.git("update-index", "--force-remove", "-z", "--stdin", stdin="".join(f"{old}\0" for old in gone))
        rest = "".join(f"{name}\0" for name in self.files if name not in gone)
        self.git("add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul", stdin=rest)
        staged = kw._names(self.git("diff-index", "--cached", "--name-only", "--no-renames", "-z", self.parent).out)
        if differs := sorted(set(staged) ^ set(self.files)):
            raise Refusal("staged-differs", f"what Git staged is not what was listed: {', '.join(differs)}", differs)
        if now := self.names(tree, self.git("write-tree").out.strip()):
            raise Refusal("changed-after-check", f"changed after the check, so nothing was committed: {', '.join(now)}", now)

    @contextmanager
    def staging(self) -> Iterator[None]:
        """Give the index its old content back when no commit comes of it."""
        old = self.git("write-tree", check=False)
        try:
            yield
        except Exception:
            self.git("read-tree", old.out.strip() if old.exit == 0 else self.parent, check=False)
            raise


def _changed(run: Run, old: str, new: str) -> list[str]:
    return kw._names(git(run.repo, "diff-tree", "-r", "--name-only", "--no-renames", "-z", old, new).out)


def _refuse_foreign(kind: str, names: Iterable[str], allowed: Callable[[str], bool], links: Iterable[str] = ()) -> None:
    """Refuse every path that this commit may not hold."""
    names = sorted(names)
    never = [name for name in names if name.split("/")[0] in _NEVER or name in links]
    foreign = [name for name in names if name not in never and not allowed(name)]
    why = "outside the files that this task owns" if kind == "task" else f"not among the files of a {kind} commit"
    others = f"{why}: {', '.join(foreign)}{_FREEZE_PLACES if kind == 'freeze' else ''}" if foreign else ""
    if never:
        raise Refusal("never-committed", f"these are never committed, so leave them out: {', '.join(never)}{f'. Also {others}' if others else ''}", never)
    if foreign:
        raise Refusal("foreign-file" if kind == "task" else "not-in-kind", others, foreign)


def _refuse_submodules(names: Iterable[str]) -> None:
    if names := sorted(names):
        raise Refusal("new-submodule", f"this would add or change a submodule: {', '.join(names)}", names)


def _slashes(run: Run, files: Iterable[str] | None) -> list[str]:
    """Windows users write ``src\\a.py`` for what Git calls ``src/a.py`` (AM-103)."""
    return [name.replace("\\", "/") if run.deps.os_name == "nt" else name for name in files or ()]


def _listed(run: Run, path: Path, files: Iterable[str] | None, parent: str) -> tuple[str, ...]:
    """The names given with ``--file``, each one plain path to a file, as Git writes it."""
    names = tuple(dict.fromkeys(_slashes(run, files)))
    if not names:
        raise Refusal("empty-file-list", "name every file of this commit with --file")
    for name in names:
        plain = isinstance(name, str) and "\0" not in name and name == PurePosixPath(name).as_posix()
        if not plain or name == "." or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
            raise Refusal("bad-path", f"{name!r} is not a plain path below the project", (str(name),))
        if kw._is_real_folder(krun_env.contained(path, name, run.record["packages"]["links"].get(str(path)) or {})) and (
                name not in kw._tree(run.repo, parent)):  # one that was a file or a link is gone, and that is a change
            raise Refusal("bad-path", f"{name} is a folder. Name each file in it", (name,))
    return names


def _refuse_branch(run: Run, branch: str) -> None:
    """The record says which branch this is, and a record can be wrong. So its name is judged too."""
    if branch.casefold() in {name.casefold() for name in protected_branches(run.repo)}:
        raise Refusal("protected-branch", f"{branch} is a default or protected branch. Kata never commits there", (branch,))
    if not branch.startswith(f"kata/{run.dir.name}/"):
        raise Refusal("foreign-branch", f"{branch} is not a branch of this run", (branch,))


def _refuse_judged(run: Run) -> None:
    judging = [str(one["id"]) for one in krun_record.open_fingerprints(run) if one["role"] in krun_fingerprint.JUDGES]
    if judging:
        raise Refusal("fingerprint-open", f"an evaluation is open, so nothing is committed. Fingerprint {', '.join(judging)}", judging)


# --------------------------------------------------------------------------- #
# From the files to the commit (L16 steps 5 to 8)
# --------------------------------------------------------------------------- #


def _settle(work: _Work, name: str, check: Callable[[str], object], judge: Callable[[str], object], plan: Plan | None, task: str | None,
            attempt: str | None) -> tuple[str, HookResult]:
    """Repeat check, staging and hooks until nothing changes any more. Returns the tree that passed all of it.

    ``check`` gets the tree of the files and raises when it does not pass. ``judge`` gets the staged tree and raises when
    its content breaks a rule of its kind.
    """
    run, message = work.run, read_in(work.run.dir, f"messages/{name}")
    moving: list[str] = []
    for _ in range(PASSES):
        _refuse_hooks(work, plan, task)
        tree = work.complete()
        check(tree)
        work.left.update(work._ignored())  # there were none before the check
        if moving := work.names(tree, work.tree()):
            continue
        work.complete()
        work.stage(tree)
        judge(tree)
        write_in(run.dir, f"messages/{name}", message)  # hooks start from the original text each time
        hooks = krun_hooks.run_hooks(run, work.path, tree, run.dir / "messages" / name, attempt=attempt)
        # A hook that repairs files usually fails too. Its repair is tested, and then it runs again.
        if moving := sorted({*work.names(tree, work.tree()), *work.names(tree, work.git("write-tree").out.strip())}):
            continue
        if hooks.failed:
            raise _HookFailed(hooks.failed, hooks.notes)
        _refuse_hooks(work, plan, task)
        return tree, hooks
    raise Refusal("files-keep-changing", f"still changing after {PASSES} passes: {', '.join(moving)}", moving)


def _refuse_hooks(work: _Work, plan: Plan | None, task: str | None) -> None:
    if changed := krun_hooks.changed_hooks(work.run, work.path, plan, task):
        raise Refusal("hooks-changed", f"the project's hooks are not those of the start: {', '.join(changed)}", changed)


def _commit(work: _Work, name: str, tree: str, trailers: Mapping[str, list[str]], waived: Iterable[str], attempt: str | None) -> str:
    """Build the commit from ``tree``, examine it, and only then move the branch to it. The record is saved in between."""
    run, message = work.run, read_in(work.run.dir, f"messages/{name}")
    if krun_resume.Commit((), "", message.decode("utf-8", "replace")).trailers != trailers:
        raise Refusal("bad-trailer", "after the project's hooks the Kata-* lines are no longer the end of the message", tuple(trailers))
    signs = work.git("config", "--type=bool", "--get", "commit.gpgSign", check=False).out.strip() == "true"
    if signs and run.record["startingCheck"]["signing"] != "unsigned":  # the operator's choice of L25
        made = work.git("commit-tree", "-S", "-p", work.parent, tree, stdin=message)
    else:
        made = work.git("commit-tree", "-p", work.parent, tree, stdin=message)
    commit = made.out.strip()
    known = krun_resume._commit(run, commit)
    if (known.parents, known.tree, known.message.encode("utf-8", "surrogateescape")) != ((work.parent,), tree, message.rstrip(b"\n") + b"\n"):
        raise Refusal("wrong-commit", "the commit that Git made does not hold the tested files or the message", (commit,))
    choices = [choice for choice in run.record["choices"]
               if choice["kind"] == "skip-hook" and choice["name"] in waived and choice["scope"] in ("run", f"commit:{attempt}")]
    for choice in choices:
        choice.setdefault("commits", []).append(commit)
    run.save()
    subject = message.decode("utf-8", "replace").splitlines()[0]
    moved = work.git("update-ref", "-m", f"commit: {subject}", f"refs/heads/{work.branch}", commit, work.parent, check=False)
    if moved.exit != 0:
        for choice in choices:
            choice["commits"].remove(commit)
        run.save()
        raise Refusal("branch-moved", f"{work.branch} is no longer at {work.parent}, so nothing was committed", (work.branch, work.parent))
    run.deps.fault("commit-made")
    return commit


def _forget_unmade(run: Run) -> None:
    """Drop the commits from the waivers that a killed operation announced and did not make."""
    mine = f"refs/heads/kata/{run.dir.name}/"
    for choice in run.record["choices"]:
        if choice.get("commits"):
            choice["commits"] = [one for one in choice["commits"] if git(run.repo, "for-each-ref", "--contains", one, mine, check=False).out]


def _told(hooks: HookResult) -> tuple[list[dict], list[str]]:
    """The hooks for ``data``, and what the operator should read about them."""
    notes = [f"This commit was made without the hook {name}, as the operator decided." for name in hooks.waived] + list(hooks.notes)
    return [{key: entry[key] for key in ("id", "hook", "state")} for entry in hooks.hooks], notes


# --------------------------------------------------------------------------- #
# The operator's checkout (L15)
# --------------------------------------------------------------------------- #


def _main_text(run: Run, difference: krun_fingerprint.Difference) -> str:
    text = (f"The main checkout changed during the run: {', '.join(difference.files)}. Nothing was reverted. The copy from the start is in "
            f"{run.dir / 'safety'}. ")
    if run.record["attended"]:
        text += f"If the operator made these changes: `choice --kind accept-main-change --shown {difference.sha256}`"
    else:  # nobody can be asked, so the caller accepts the present state and only this commit stops
        text += "The run goes on from the present state, so this needs no `choice`: repeat the call"
    inputs = krun_fingerprint.compare_inputs(run)
    if inputs.files:
        text += (f". For the run to use the new content of {', '.join(inputs.files)} from now on, instead: "
                 f"`choice --kind accept-inputs --shown {inputs.sha256}`")
    return text


# --------------------------------------------------------------------------- #
# task-commit (L16)
# --------------------------------------------------------------------------- #


def _refuse_claude_only(run: Run) -> None:
    if not run.record["codexBuilds"]:
        raise Refusal("use-record-commit", "in this run Claude Code commits with ordinary Git and registers it: record-commit --kind K --commit C")


def op_task_commit(run: Run, args: Namespace) -> OpResult:
    """``--task --file... --message``. Checks and commits the work of an ended Codex worker.

    ``data``: ``task``, ``attempt``, ``state``, ``commit``, ``files``, ``result`` (the check, as for ``check``; only its number when Claude Code
    registered it) and ``hooks`` (``id``, ``hook``, ``state``). A failed check gives exit 1 with ``commit`` null. After every refusal but
    the first ones, which change nothing, the task is ``unverified``, so that its worker can go on; unattended, a refusal that needs an
    answer parks it.
    """
    krun_record.require_open_for_work(run)
    _refuse_claude_only(run)
    task, state = args.task, krun_record.task_state(run, args.task)
    if state not in ("unverified", "verified-uncommitted"):
        raise BadMove(task, state, "committed", "only the work of a worker that has ended is committed")
    attempt = run.record["tasks"][task]["attempts"][-1]
    if attempt["worker"] == "claude-native":
        raise Refusal("use-record-commit", f"the worker of {task} commits by itself. Register it: record-commit --kind task --task {task} --commit C",
                      (task,))
    _refuse_judged(run)
    plan = kw._plan(run)
    if task not in plan.tasks:
        raise Refusal("unknown-task", f"the frozen plan has no task {task}", (task,))
    owned, mark = plan.ownership[task], f"{task}#{attempt['n']}"
    message, trailers = _compose(run, "task", args.message, mark)
    _refuse_branch(run, attempt["branch"])
    tip = kw._tip(run.repo, attempt["branch"])
    if tip != attempt["base"]:
        raise Refusal("task-moved", f"{attempt['branch']} is at {tip}, but the record says {attempt['base']}. Use resume", (str(tip), attempt["base"]))
    path = Path(attempt["path"])
    match_worktree(run.repo, path, attempt["branch"])

    notes: list[str] = []
    last: list[krun_checks.CheckResult] = []
    registered = _registered(run, task, attempt)

    def check(tree: str) -> None:
        """Step 5, and the record of it."""
        if registered is not None:
            _refuse_unchecked(work, registered)
            number = registered["id"]
        else:
            last[:] = [krun_checks.run_check(run, "task", task=task, notes=notes)]
            if last[0].verdict != krun_checks.PASS:
                raise _CheckFailed(last[0])
            number = last[0].id
        attempt.update(result=number, tree=tree)
        if krun_record.task_state(run, task) == "unverified":
            move(run, task, "verified-uncommitted")
        run.save()

    def back() -> None:
        """A refused commit leaves the task to its worker (AM-45). What Claude Code registered stays true."""
        if krun_record.task_state(run, task) == "verified-uncommitted":
            move(run, task, "unverified")
        kept = registered or {"id": None, "tree": None}
        attempt.update(result=kept["id"], tree=kept["tree"])

    def stop(code: str, text: str, items: Iterable[str], options: Iterable[str] = ()) -> Refusal:
        """Nobody is there to answer, so the task waits with its question, and other tasks go on."""
        back()
        number = krun_record.ask(run, "task", text, options, task=task)
        return Refusal(code, f"{text}\n{task} is parked with question {number}", items)

    try:
        work = _Work(run, "task", path, attempt["branch"], attempt["base"], _listed(run, path, args.file, attempt["base"]),
                     lambda name: any(krun_hooks._covers(entry, name) for entry in owned), tuple(owned), tuple(plan.build_outputs[task]))
        work.look()
        difference = krun_fingerprint.compare_main(run)
        if difference.files:
            text = _main_text(run, difference)
            if run.record["attended"]:
                raise Question("main-changed", text, ("accept the change", "stop"), difference.files)
            refusal = stop("main-changed", text, difference.files)
            with suppress(Refusal):  # it was edited again just now: the next commit reports that
                krun_fingerprint.accept_main(run, difference.sha256)
            raise refusal
        notes += difference.notes
        _forget_unmade(run)
        with _stored(run, message) as name, work.staging():
            tree, hooks = _settle(work, name, check, lambda tree: None, plan, task, mark)
            commit = _commit(work, name, tree, trailers, hooks.waived, mark)
    except _CheckFailed as failed:
        back()
        run.save()
        return krun_checks._finished(failed.result, notes, task=task, attempt=attempt["n"], state=krun_record.task_state(run, task), hooks=[])
    except _HookFailed as failed:
        question = failed.question(run)
        back()
        error = question if run.record["attended"] else stop(question.code, question.text, question.items, question.options)
        run.save()
        raise error from None
    except (Refusal, Question):
        if krun_record.task_state(run, task) != "parked":
            back()
        run.save()
        raise
    attempt["tip"] = commit
    move(run, task, "committed")
    run.save()
    ran, more = _told(hooks)
    if work.left:
        more.append(f"The check left these files, which Git ignores. They are not in the commit: {', '.join(sorted(work.left))}")
    return OpResult({"task": task, "attempt": attempt["n"], "state": "committed", "commit": commit, "files": sorted(work.files),
                     "result": krun_checks._summary(last[0]) if last else attempt["result"], "hooks": ran}, notes=tuple(dict.fromkeys([*notes, *more])))


def _registered(run: Run, task: str, attempt: Mapping) -> dict | None:
    """The result that takes the place of Kata's own check when Claude Code conducts. None when Codex does."""
    if run.record["host"] == "codex":
        return None
    for result in krun_record.results(run):
        if result["id"] == attempt["result"] and (result.get("level"), result.get("task"), result.get("verdict")) == ("task", task, krun_checks.PASS):
            return result
    raise Refusal("not-checked", f"no passed check of {task} is registered. Run it and call record-check --level task --task {task}", (task,))


def _refuse_unchecked(work: _Work, result: Mapping) -> None:
    """The files must still be those of the registered check. It does not cover an ignored file unless that was staged."""
    renamed = work.renamed().values()
    now = krun_checks.tree_of(work.run, work.path, [name for name in work.files if name not in renamed])
    if changed := work.names(result["tree"], now):
        raise Refusal("changed-since-check", f"not as they were when the check was registered: {', '.join(changed)}. Run the check again and register it. "
                      "An ignored file has to be staged before that (git add -f)", changed)


# --------------------------------------------------------------------------- #
# The rules of the conductor's three kinds (L17)
# --------------------------------------------------------------------------- #


def _kind_files(run: Run, kind: str, parent: str, contract: str | None) -> Callable[[str], bool]:
    """Whether a commit of this kind on top of ``parent`` may hold a path."""
    plan = run.record["plan"]["path"] or ""
    names = {"run": run.dir.name, "plan": plan, "spec": PurePosixPath(plan).parent.as_posix(), "contract": contract or ""}
    patterns = [re.compile(pattern.format(**{name: re.escape(value) for name, value in names.items()})) for pattern in FILES[kind]]

    def outside(name: str) -> bool:
        """Code, not a document of Kata, where this run may not change it."""
        last = name.rpartition("/")[2]
        code = name.startswith("contracts/") or last in _SEEDS or last in krun_fingerprint.LOCKFILES
        return code and (krun_permission.writes_documents(run) or not krun_permission.within(run, name))

    if kind != "freeze":
        return lambda name: any(pattern.fullmatch(name) for pattern in patterns) and not outside(name)
    before, start = kw._tree(run.repo, parent), kw._tree(run.repo, run.record["start"]["commit"])
    # Without a target in kata.config a project is a new one (protocol/config.md).
    is_new = (krun_record.config(run).get("target") or {}).get("kind", "greenfield") == "greenfield"

    def allowed(name: str) -> bool:
        if outside(name):
            return False
        if any(pattern.fullmatch(name) for pattern in patterns) or name == ".gitignore":
            return True
        if name == "AGENTS.md":  # only one that the grill of this run created
            return name not in start
        last = name.rpartition("/")[2]
        return is_new and name not in before and (last in _SEEDS or last in krun_fingerprint.LOCKFILES)
    return allowed


def _superseded(trailers: Mapping[str, list[str]]) -> tuple[str, str]:
    """The contract that a ``contract`` commit changes, and its new hash."""
    values = trailers.get("Kata-Supersede", [])
    if not values:
        raise Refusal("missing-trailer", "a contract commit needs the line 'Kata-Supersede: <contract>@<new hash>'", ("Kata-Supersede",))
    found = _SUPERSEDE.fullmatch(values[0])
    if len(values) != 1 or not found:
        raise Refusal("bad-trailer", "a contract commit names one contract: 'Kata-Supersede: <contract>@<8 to 64 lower-case hex characters>'", values)
    return found[1], found[2]


def _blob(run: Run, tree: str, name: str) -> bytes | None:
    """A file as a commit or tree holds it. None when it is not there."""
    done = git(run.repo, "cat-file", "blob", f"{tree}:{name}", check=False)
    return done.out.encode("utf-8", "surrogateescape") if done.exit == 0 else None


@dataclass(frozen=True)
class _Follows:
    """What the record must take over with a commit: the content of a freeze, whether a contract changed the plan, and the tasks that start again."""

    freeze: str | None = None
    plan: bool = False
    invalidated: tuple[str, ...] = ()


def _judge_kind(run: Run, kind: str, parent: str, tree: str, trailers: Mapping[str, list[str]], message: str) -> _Follows:
    """Check the content of a commit of the conductor, from its tree alone. The same for ``commit`` and ``record-commit``."""
    changed = _changed(run, parent, tree)
    follows = {"freeze": _judge_freeze, "contract": _judge_contract, "closeout": _judge_closeout}[kind](run, parent, tree, changed, trailers, message)
    before = copy.deepcopy(run.record)
    try:  # a running worker, for example, has to be stopped first. Better to know that before the commit
        _record_kind(run, parent, follows)
    finally:
        run.record = before
    return follows


def _judge_freeze(run: Run, parent: str, tree: str, changed: list[str], trailers: Mapping, message: str) -> _Follows:
    known = run.record["plan"]
    if known["commit"]:
        before = kw._tree(run.repo, parent)
        if used := [name for name in changed if name.startswith("contracts/") and name in before]:
            raise Refusal("contract-in-use", f"tasks already build on these. Change them with a contract commit: {', '.join(used)}", used)
    if ".gitignore" in changed:
        old, new = ((_blob(run, one, ".gitignore") or b"").decode("utf-8", "surrogateescape").splitlines() for one in (parent, tree))
        if [line for line in new if line not in _KATA_LINES or line in old] != old:
            raise Refusal("gitignore-line", "a freeze commit may add the line for .kata to .gitignore, and change nothing else in it", (".gitignore",))
    return _Follows(freeze=tree)  # ``_record_kind`` looks at the plan in it


def _line_only_in_main(run: Run, commit: str) -> tuple[str, ...]:
    """What to say when the line that ``begin --add-ignore-line`` added is missing in the run's branch (AM-108)."""
    try:
        there = read_in(run.repo, ".gitignore").decode("utf-8", "surrogateescape").splitlines()
    except (Refusal, OSError):
        return ()
    here = (_blob(run, commit, ".gitignore") or b"").decode("utf-8", "surrogateescape").splitlines()
    if not set(_KATA_LINES) & set(there) or set(_KATA_LINES) & set(here):
        return ()
    return ("The line for .kata is only in the .gitignore of the main checkout, not in this branch. Make one more freeze commit with "
            "--from-main .gitignore (on Claude Code: commit that file, then record-commit). If that file has other changes of yours, add only this line in the "
            "integration worktree and use --file .gitignore.",)


def _judge_contract(run: Run, parent: str, tree: str, changed: list[str], trailers: Mapping, message: str) -> _Follows:
    contract, pin = _superseded(trailers)
    known, builds = run.record["plan"], run.record["codexBuilds"]
    if not any(name.startswith(f"contracts/{contract}/") for name in changed):
        raise Refusal("contract-unchanged", f"this commit changes nothing in contracts/{contract}/", (contract,))
    surface = _surface(run, tree, contract)
    if not surface.startswith(pin):
        raise Refusal("wrong-surface", f"Kata-Supersede names the hash {pin}, but the new surface of {contract} has {surface}", (pin, surface))
    old, new = (krun_plan.load_plan(run.repo, one, known["path"], codex_builds=builds) for one in (kw._plan(run).commit, tree))
    texts = [re.sub(rf"(?<![A-Za-z0-9._-]){re.escape(contract)}@[0-9a-f]{{8,64}}(?![0-9A-Za-z])", f"{contract}@", (_blob(run, one, known["path"])
             or b"").decode("utf-8", "surrogateescape")) for one in (old.commit, tree)]
    if texts[0] != texts[1]:
        raise Refusal("other-plan", f"a contract commit may change only the hash of {contract} in the plan. Any other change needs a new run", (known["path"],))
    edges = [(task, *edge.split("@")) for task, entries in new.builds_against.items() for edge in entries]
    if stale := sorted({task for task, name, value in edges if name == contract and not surface.startswith(value)}):
        raise Refusal("stale-pin", f"in the plan these tasks still build on another version of {contract}: {', '.join(stale)}", stale)
    from contract_edges import invalidation_set  # loads parsers, which only this kind needs

    expected, given = invalidation_set(new.builds_against, contract), trailers.get("Kata-Invalidated", [])
    if sorted(given) != expected:
        raise Refusal("wrong-invalidated", f"Kata-Invalidated must name exactly the tasks that build on {contract}, one line each: "
                      f"{', '.join(expected) or 'none'}", expected)
    return _Follows(plan=old.sha256 != new.sha256, invalidated=tuple(expected))


def _surface(run: Run, tree: str, contract: str) -> str:
    """The surface hash of a contract as ``tree`` holds it. The worktree can differ from a commit that is only registered."""
    from contract_edges import surface_hash

    top, folder = f"contracts/{contract}/", f"contract-{run.deps.token(16)}"
    try:
        for name, mode in kw._tree(run.repo, tree).items():
            if not name.startswith(top):
                continue
            if not mode.startswith("100"):
                raise Refusal("contract-unreadable", f"{name} is not a plain file", (contract, name))
            write_in(run.dir, f"{folder}/{name.removeprefix(top)}", _blob(run, tree, name) or b"")
        return surface_hash(run.dir / folder)
    except (ValueError, RuntimeError) as error:
        why = str(error).replace(str(run.dir / folder), top)
        raise Refusal("contract-unreadable", f"the surface of {contract} cannot be read: {why}", (contract,)) from error
    finally:
        kw._delete_all(run.dir, folder)


def _judge_closeout(run: Run, parent: str, tree: str, changed: list[str], trailers: Mapping, message: str) -> _Follows:
    """Nothing private in what will be published: no absolute place on this machine and no session."""
    private = _private(run)
    texts = {"message": message.encode("utf-8", "surrogateescape"), **{name: _blob(run, tree, name) for name in changed}}
    found = []
    for name, data in texts.items():
        if data is None:  # deleted
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = "\0"
        if "\0" in text:
            raise Refusal("not-text", f"{name} is not plain UTF-8 text, so it cannot be searched for private paths", (name,))
        found += [f"{name}:{number}" for number, line in enumerate(text.splitlines(), start=1)
                  if any(_names(one, form) for form in (_plain(line), _plain(unquote(line))) for one in private)]
    if found:
        raise Refusal("private-content", f"these lines hold a path of this machine or a session id. Write paths relative to the repository: {', '.join(found)}",
                      found)
    if _LEDGER in changed:
        _refuse_unapproved_row(run, parent, tree)
    return _Follows()


def _plain(text: str) -> str:
    """One spelling for a path: also as JSON or Windows writes it, and in any letter case."""
    return text.replace("\\\\", "/").replace("\\", "/").casefold()


def _names(private: str, text: str) -> bool:
    """Whether ``text`` holds the path or id. A path of one part, such as /app, is also the end of many harmless ones."""
    if not re.fullmatch(r"/[^/]+", private):
        return private in text
    return re.search(rf"(?<![\w.~-]){re.escape(private)}(?![\w.-])", text) is not None


def _private(run: Run) -> set[str]:
    attempts = [attempt for entry in run.record["tasks"].values() for attempt in entry["attempts"]]
    places = [run.deps.home, run.repo, run.common, _SET, run.record["integration"]["path"], *(attempt["path"] for attempt in attempts)]
    paths = {form for place in places if place for form in (str(place), os.path.realpath(place))}
    paths |= {path.removeprefix("/private") for path in paths if path.startswith("/private/")}  # macOS has two names for these
    sessions = {run.session, *(one["id"] for one in run.record["sessions"]), *(attempt["session"] for attempt in attempts)}
    return {_plain(one) for one in {*(path.rstrip("/\\") for path in paths), *(session for session in sessions if session)} if len(one) > 1}


def _refuse_unapproved_row(run: Run, parent: str, tree: str) -> None:
    """The ledger may gain one line: the saved row, which the operator approved (L17)."""
    old, new = ((_blob(run, one, _LEDGER) or b"").decode("utf-8", "surrogateescape") for one in (parent, tree))
    asked = [question for question in run.record["questions"] if _LEDGER in question["text"] and question["scope"] == "run"]
    approved = bool(asked) and (asked[-1]["answer"] or "").strip().casefold() == "approve"
    try:
        row = json.loads(read_in(run.dir, "telemetry-row.json"))
        added = json.loads(new.removeprefix(old)) if old.endswith("\n") and new.startswith(old) else None
    except (FileNotFoundError, ValueError):
        row = added = None
    if not approved or row is None or added != row:
        raise Refusal("telemetry-not-approved", f"{_LEDGER} may only gain the row that was saved as telemetry-row.json, and only after the operator answered "
                      f"'approve' to a question of scope run that names {_LEDGER}. Otherwise the row stays in the run's record", (_LEDGER,))


def _record_kind(run: Run, commit: str, follows: _Follows) -> None:
    """Let the record follow a commit of the conductor, as ``krun_resume`` does for one whose operation was killed. Not saved."""
    for task in follows.invalidated:
        if krun_record.task_state(run, task) != "not-started":
            move(run, task, "not-started")
    if follows.freeze:
        krun_resume.follow_freeze(run, follows.freeze, commit)
    if follows.plan:
        run.record["plan"]["commit"] = commit
        kw.drop_next_plan(run)
    run.record["integration"]["commit"] = commit


# --------------------------------------------------------------------------- #
# commit (L17)
# --------------------------------------------------------------------------- #


def _refuse_kind(run: Run, kind: object) -> None:
    if kind not in krun_resume.KINDS:
        raise Refusal("unknown-kind", f"{kind!r} is not a kind of commit. There are {', '.join(('task', *krun_resume.KINDS))}", (str(kind),))
    if kind == "freeze" and not (run.record["startingCheck"]["done"] and run.record["plan"]["path"]):
        raise Refusal("start-checks-not-done", "the plan is frozen into the run only after start-checks has finished")


def op_commit(run: Run, args: Namespace) -> OpResult:
    """``--kind freeze|contract|closeout --file... [--from-main F]... --message``. Commits documents of the conductor in the integration worktree.

    ``data``: ``kind``, ``commit``, ``files``, ``invalidated`` (tasks that start again) and ``hooks`` as for ``task-commit``. After a refusal the record
    is as before and copies from ``<main>`` are gone again. A failing hook is a question; only an unattended ``contract`` or ``closeout`` is refused
    instead, because the work can go on without it.
    """
    krun_record.require_open_for_work(run)
    _refuse_claude_only(run)
    kind = args.kind
    if kind == "task":
        raise Refusal("use-task-commit", "the work of a task is committed with task-commit")
    _refuse_kind(run, kind)
    _refuse_judged(run)
    message, trailers = _compose(run, kind, args.message)
    contract = _superseded(trailers)[0] if kind == "contract" else None
    path, parent = kw._integration(run)
    branch = run.record["integration"]["branch"]
    _refuse_branch(run, branch)
    match_worktree(run.repo, path, branch)
    from_main = tuple(dict.fromkeys(_slashes(run, args.from_main)))
    work = _Work(run, kind, path, branch, parent, _listed(run, path, [*(args.file or ()), *from_main], parent), _kind_files(run, kind, parent, contract))
    work.look()
    difference = krun_fingerprint.compare_main(run)
    if difference.files:
        text = _main_text(run, difference)
        if run.record["attended"]:
            raise Question("main-changed", text, ("accept the change", "stop"), difference.files)
        krun_fingerprint.accept_main(run, difference.sha256)  # one edit stops one commit
        raise Refusal("main-changed", text, difference.files)
    _forget_unmade(run)

    def judge(tree: str) -> None:
        follows[:] = [_judge_kind(run, kind, parent, tree, trailers, message.decode())]

    follows: list[_Follows] = []
    mark = krun_record.conductor_commit(run, kind)
    plan = kw._plan(run) if run.record["plan"]["commit"] else None  # it says which hooks a merged task was allowed to change
    try:
        with _from_main(work, from_main), _stored(run, message) as name, work.staging():
            tree, hooks = _settle(work, name, lambda tree: None, judge, plan, None, mark)
            commit = _commit(work, name, tree, trailers, hooks.waived, mark)
    except _HookFailed as failed:
        question = failed.question(run)
        if run.record["attended"] or kind == "freeze":  # without its plan the run cannot go on
            raise question from None
        raise Refusal(question.code, f"{question.text}\nThis {kind} commit is missing. Report that; the files stay in {path}", question.items) from None
    _record_kind(run, commit, follows[0])
    run.save()
    ran, notes = _told(hooks)
    notes = [*notes, *(_line_only_in_main(run, commit) if kind == "freeze" else ())]
    return OpResult({"kind": kind, "commit": commit, "files": sorted(work.files), "invalidated": list(follows[0].invalidated), "hooks": ran},
                    notes=tuple(dict.fromkeys([*difference.notes, *notes])))


@contextmanager
def _from_main(work: _Work, names: tuple[str, ...]) -> Iterator[None]:
    """Copy documents from ``<main>`` into the worktree, and take the copies back when no commit comes of it."""
    run, before = work.run, {}
    _refuse_foreign(work.kind, names, work.allowed, work.links)
    uncommitted = work.names(work.parent, work.tree()) if names else []
    fresh: dict[str, bytes] = {}
    for name in names:
        try:
            fresh[name] = read_in(run.repo, name)
        except FileNotFoundError:
            raise Refusal("file-missing", f"{name} does not exist in the main checkout", (name,)) from None
        with suppress(FileNotFoundError):
            before[name] = read_in(work.path, name)
        if name in uncommitted and before.get(name) != fresh[name]:
            raise Refusal("would-overwrite", f"{name} has other uncommitted changes in the integration worktree. Commit those, or remove them first", (name,))
    written = [name for name in names if before.get(name) != fresh[name]]
    try:
        for name in written:
            write_in(work.path, name, fresh[name])
        yield
    except Exception:
        for name in written:
            if name in before:
                write_in(work.path, name, before[name])
            else:
                with suppress(FileNotFoundError):
                    remove_in(work.path, name)
                    kw._remove_empty_parents(work.path, name)
        raise


# --------------------------------------------------------------------------- #
# record-commit (L17, L32)
# --------------------------------------------------------------------------- #


def op_record_commit(run: Run, args: Namespace) -> OpResult:
    """``--kind task|freeze|contract|closeout --commit [--task]``. Registers a commit that Claude Code made with ordinary Git.

    ``--commit`` is the full id. ``data``: ``kind``, ``task`` and ``state`` (null except for ``task``), ``commit``, ``files`` and ``invalidated``.
    The commit exists already, so a refusal changes nothing, neither the record nor the commit.
    """
    kind = args.kind
    if kind != "task" and kind not in krun_resume.KINDS:
        _refuse_kind(run, kind)
    if run.record["host"] == "codex" or (run.record["codexBuilds"] and kind != "task"):
        raise Refusal("use-krun-commits", "in this run Kata makes these commits itself, so that hooks run only confined: "
                      f"{'task-commit' if kind == 'task' else f'commit --kind {kind}'}")
    if (args.task is not None) != (kind == "task"):
        raise Refusal("bad-arguments", "--task goes with the kind task, and only with it")
    if not isinstance(args.commit, str) or not _FULL_COMMIT.fullmatch(args.commit):
        raise Refusal("bad-commit", f"{args.commit!r} is not a full commit id", (str(args.commit),))
    data = _register_task(run, args.task, args.commit) if kind == "task" else _register_kind(run, kind, args.commit)
    run.save()
    return OpResult({"kind": kind, "task": None, "state": None, "commit": args.commit, "invalidated": [], **data},
                    notes=_line_only_in_main(run, args.commit) if kind == "freeze" else ())


def _refuse_unless_tip(run: Run, branch: str, commit: str) -> None:
    _refuse_branch(run, branch)
    if (tip := kw._tip(run.repo, branch)) != commit:
        raise Refusal("not-the-tip", f"{branch} is at {tip}, not at {commit}", (commit, str(tip)))


def _added_submodules(run: Run, old: str, new: str) -> list[str]:
    fields = kw._names(git(run.repo, "diff-tree", "-r", "--raw", "--no-renames", "-z", old, new).out)
    return [name for facts, name in zip(fields[::2], fields[1::2], strict=True) if facts.split(" ")[1] == "160000"]


def _register_task(run: Run, task: str, commit: str) -> dict:
    """The newest commit of a Claude worker. It holds only owned files, and exactly those that the registered check saw."""
    state = krun_record.task_state(run, task)
    if state not in ("unverified", "verified-uncommitted"):
        raise BadMove(task, state, "committed", "only the work of a worker that has ended is registered")
    attempt = run.record["tasks"][task]["attempts"][-1]
    if attempt["worker"] != "claude-native":
        raise Refusal("use-task-commit", f"the worker of {task} does not commit. Use task-commit", (task,))
    _refuse_unless_tip(run, attempt["branch"], commit)
    base = attempt["base"]
    if commit == base:
        raise Refusal("nothing-committed", f"{task} has no commit of its own yet", (task,))
    if not kw._is_ancestor(run.repo, base, commit):
        raise Refusal("not-a-descendant", f"{commit} does not descend from {base}, where {task} started", (commit, base))
    owned, files = kw._plan(run).ownership.get(task, []), _changed(run, base, commit)
    _refuse_submodules(_added_submodules(run, base, commit))
    _refuse_foreign("task", files, lambda name: any(krun_hooks._covers(entry, name) for entry in owned))
    made = krun_resume._commit(run, commit)
    # Workers write other messages today, and that stays so. Only a trailer that says something else is refused.
    for name, value in _own_trailers(run, "task", f"{task}#{attempt['n']}").items():
        if made.trailers.get(name, [value]) != [value]:
            raise Refusal("wrong-trailer", f"{name} is {', '.join(made.trailers[name])}, but this is {value}", (name,))
    result = _registered(run, task, attempt)
    if changed := _changed(run, result["tree"], made.tree):
        raise Refusal("changed-since-check", f"the commit does not hold what the registered check saw: {', '.join(changed)}. Run the check again and "
                      "register it first", changed)
    move(run, task, "committed")
    attempt.update(tip=commit, tree=made.tree)
    return {"task": task, "state": "committed", "files": files}


def _register_kind(run: Run, kind: str, commit: str) -> dict:
    """A commit of the conductor. The same rules hold as when Kata makes it, and the record follows in the same way."""
    _refuse_kind(run, kind)
    _refuse_judged(run)
    known = run.record["integration"]
    _refuse_unless_tip(run, known["branch"], commit)
    made, parent = krun_resume._commit(run, commit), known["commit"]
    if made.parents != (parent,):
        raise Refusal("wrong-parent", f"the parent of {commit} is not the recorded commit {parent}", (commit, parent))
    trailers = _read_trailers(run, kind, made.message, None)
    if missing := [name for name in ("Kata-Run", "Kata-Kind") if name not in trailers]:
        raise Refusal("missing-trailer", f"the message must end with {' and '.join(missing)}", missing)
    contract = _superseded(trailers)[0] if kind == "contract" else None
    files = _changed(run, parent, commit)
    _refuse_submodules(_added_submodules(run, parent, commit))
    _refuse_foreign(kind, files, _kind_files(run, kind, parent, contract))
    follows = _judge_kind(run, kind, parent, made.tree, trailers, made.message)
    _record_kind(run, commit, follows)
    return {"files": files, "invalidated": list(follows.invalidated)}
