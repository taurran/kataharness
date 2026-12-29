"""krun_hooks.py - the project's commit hooks: the starting copy, the test at the start, and the run before a commit.

``begin`` copies the project's hook folder to ``<run>/hooks/``. From then on only that copy runs, always through
``krun_sandbox.confined``. Nothing here is ever skipped without a record: a hook that could not run is ``failed``,
one without a sample is ``not tested``, and only the operator's recorded choice makes one ``waived``.

One hook gives one *entry*, a dict that is also stored in ``<run>/results/<n>.json`` (without ``output``)::

    {"id": 4, "level": "hook", "when": "start|commit", "attempt": "T1#2" or None, "hook": "pre-commit",
     "hash": "sha256 of the hook file", "tree": "tree id", "exit": 0 or None when it was not started, "timedOut": False,
     "state": "passed|failed|not tested|waived", "why": "text" or None, "noSample": [".ts"], "output": "the last lines"}

The whole output is in ``<run>/results/<n>.log``.

Contract: DESIGN L26, L27, L8 (a plan that edits a hook), L33 (file access). Hook starts are in ``krun_git.hook_argv``.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import krun_env
import krun_git
import krun_pushblock
import krun_record
import krun_sandbox
from krun_env import Question, Refusal
from krun_plan import Plan
from krun_record import Run

#: The hooks that a commit runs, in this order.
COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg")

#: Every name that Git knows as a hook (githooks(5)).
GIT_HOOKS = frozenset({
    *COMMIT_HOOKS, "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-merge-commit", "post-commit", "pre-rebase",
    "post-checkout", "post-merge", "pre-push", "pre-receive", "update", "proc-receive", "post-receive", "post-update",
    "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite", "sendemail-validate",
    "fsmonitor-watchman", "p4-changelist", "p4-prepare-changelist", "p4-post-changelist", "p4-pre-submit",
    "post-index-change",
})

#: Seconds that one hook may take, as for a check (L23).
HOOK_TIMEOUT = 1800.0

#: How much of a hook's output an entry and a question show.
_SHOWN = 2000

SETTING = "core.hooksPath"


@dataclass(frozen=True)
class HookResult:
    """The hooks of one commit.

    ``ok`` is true only when every hook of the starting copy passed or is waived for this commit. ``tree`` is the tree
    id they saw; a commit of any other tree has no hook result. ``hooks`` holds one entry (see the module's
    docstring) per hook in the order they ran, and ends with the first that failed; hooks after it did not run.
    ``notes`` says when their sandbox was weak or missing.
    """

    ok: bool
    tree: str
    hooks: tuple[dict, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def failed(self) -> dict | None:
        """The entry of the hook that blocks the commit."""
        return next((entry for entry in self.hooks if entry["state"] == "failed"), None)

    @property
    def waived(self) -> tuple[str, ...]:
        """The hooks that this commit is made without. The caller lists the commit under them (L27)."""
        return tuple(entry["hook"] for entry in self.hooks if entry["state"] == "waived")


# --------------------------------------------------------------------------- #
# Reading a hook folder
# --------------------------------------------------------------------------- #


class _File(NamedTuple):
    digest: str
    data: bytes | None  # None for a link, which is never followed or copied
    executable: bool


def _file(data: bytes, executable: bool) -> _File:
    return _File(hashlib.sha256(data).hexdigest(), data, executable)


def _link(target: bytes) -> _File:
    return _File(hashlib.sha256(b"link\0" + target).hexdigest(), None, False)


def _scan(base: Path) -> dict[str, _File]:
    """Every file and link below ``base`` by relative name. Follows no link.

    When ``base`` itself is reached through a link, that is the one entry, named ".". What is not a folder holds no hook.
    """
    if os.path.normcase(os.path.realpath(base)) != os.path.normcase(base):
        return {".": _link(os.fsencode(os.path.realpath(base)))}
    found: dict[str, _File] = {}
    waiting = [""] if base.is_dir() else []
    try:
        while waiting:
            inside = waiting.pop()
            with os.scandir(base / inside) as listing:
                entries = list(listing)
            for entry in entries:
                name = inside + entry.name
                if entry.is_symlink() or entry.is_junction():
                    found[name] = _link(os.fsencode(os.readlink(entry.path)))
                elif entry.is_dir(follow_symlinks=False):
                    waiting.append(f"{name}/")
                else:
                    found[name] = _file(krun_env.read_in(base, name), bool(entry.stat(follow_symlinks=False).st_mode & 0o100))
    except OSError as error:
        raise Refusal("unreadable-hooks", f"the hook folder {base} cannot be read: {error.strerror}", (str(base),)) from error
    return found


def _committed(run: Run, commit: str, path: str) -> dict[str, _File]:
    """The files at or below ``path`` in a commit, by their path in the project, as a checkout would write them."""
    found: dict[str, _File] = {}
    for line in krun_git.git(run.repo, "ls-tree", "-r", "-z", commit, "--", path).out.split("\0")[:-1]:
        facts, _, name = line.partition("\t")
        mode, _, blob = facts.split(" ")
        if mode == "160000":
            raise Refusal("hook-folder-submodule", f"{name} is a submodule, so its hooks cannot be copied", (name,))
        ask = ("cat-file", "blob", blob) if mode == "120000" else ("cat-file", "--filters", f"{commit}:{name}")
        data = krun_git.git(run.repo, *ask).out.encode("utf-8", "surrogateescape")
        found[name] = _link(data) if mode == "120000" else _file(data, mode == "100755")
    return found


# --------------------------------------------------------------------------- #
# Which folder, and what is in it (L26)
# --------------------------------------------------------------------------- #


def _locate(run: Run) -> tuple[str | None, str | None, str]:
    """``setting``, ``folder`` and ``hooksDir`` of ``hooksAtStart`` (L5), as Git's settings are now."""
    value = krun_git.setting(run.repo, SETTING)
    if value is None:
        return None, None, "."
    # Git itself expands "~" and "%(prefix)" in the value of a setting that is a path.
    expanded = krun_git.git(run.repo, "config", "-z", "--type=path", f"--default={value}", "--get", "kata.no-such-setting").out
    place = Path(os.path.normpath(run.repo / expanded.removesuffix("\0")))
    hooks_dir = "."
    if (place.parent.name, place.name) == (".husky", "_"):  # its generated files call the scripts beside "_"
        place, hooks_dir = place.parent, "_"
    real = os.path.realpath(place)
    if krun_env.lies_in(run.repo, [real]) or krun_env.lies_in(run.common, [real]):
        raise Refusal("hook-folder-too-wide", f"{SETTING} names {place}, which holds the whole project", (SETTING,))
    if krun_env.lies_in(real, [run.common]):
        return value, None if real == os.path.realpath(run.common / "hooks") else real, hooks_dir
    top = next((level for level in place.parents if level.exists() and level.samefile(run.repo)), None)
    if top is not None:  # ``_scan`` reports a link on the way
        return value, place.relative_to(top).as_posix(), hooks_dir
    if krun_env.lies_in(real, [run.repo]):
        raise Refusal("hook-folder-link", f"{SETTING} names {place}, which reaches the project's hooks through a link", (SETTING,))
    return value, real, hooks_dir


def _in_project(folder: str | None) -> bool:
    return folder is not None and not os.path.isabs(folder)


def _base(run: Run, folder: str | None, checkout: Path) -> Path:
    """The hook folder on disk. Only one inside the project differs between checkouts."""
    return run.common / "hooks" if folder is None else checkout / folder


def _hook_of(name: str, os_name: str) -> str | None:
    """The hook that Git runs from a file of this name, or None."""
    stem = name.removesuffix(".exe") if os_name == "nt" else name
    return stem if stem in GIT_HOOKS else None


def _is_entry(run: Run, rel: str, hooks_dir: str) -> bool:
    """A hook entry file: named after a Git hook, at the top of the folder or where Git looks for hooks."""
    path = PurePosixPath(rel)
    return str(path.parent) in (".", hooks_dir) and _hook_of(path.name, run.deps.os_name) is not None


def _is_started(run: Run, rel: str, hooks_dir: str) -> bool:
    """An entry file that Git itself starts. Without it the hook fails; Husky's script beside ``_`` could be missed quietly."""
    return _is_entry(run, rel, hooks_dir) and PurePosixPath(rel).parent == PurePosixPath(hooks_dir)


def save_hooks(run: Run) -> dict:
    """Copy the project's hook folder to ``<run>/hooks/`` and return ``hooksAtStart`` (L5), with empty ``states``.

    For ``begin``, after the push block is installed. Also puts the value into ``run.record``, without saving. Files that
    the starting commit holds come from there, the others from ``<main>``. No link is followed. A hook that is itself a link
    is recorded but not copied, so it cannot run, and the test at the start fails it. Any other link in the folder is
    refused, because a hook could miss what it leads to and pass.
    """
    setting, folder, hooks_dir = _locate(run)
    found = _scan(_base(run, folder, run.repo))
    if _in_project(folder):
        committed = _committed(run, run.record["start"]["commit"], folder)
        found.update((name.removeprefix(f"{folder}/"), file) for name, file in committed.items())
    links = sorted(rel for rel, file in found.items() if file.data is None and not _is_started(run, rel, hooks_dir))
    if links:
        shown = [_shown(run, folder, rel) for rel in links]
        raise Refusal("hook-folder-link", f"links in the project's hook folder cannot be copied: {', '.join(shown)}. "
                                          "Replace each with a file or folder, or let core.hooksPath name the real folder.", shown)
    for rel, file in sorted(found.items()):
        if file.data is not None:
            krun_env.write_in(run.dir, f"hooks/{rel}", file.data, new=True)
            os.chmod(run.dir / "hooks" / rel, 0o755 if file.executable else 0o644)
    run.record["hooksAtStart"] = {
        "setting": setting, "folder": folder, "hooksDir": hooks_dir,
        "files": {rel: file.digest for rel, file in sorted(found.items())}, "states": {},
    }
    return run.record["hooksAtStart"]


def _shown(run: Run, folder: str | None, rel: str) -> str:
    """The name that a message uses: the path in the project, or the whole path of a file outside it."""
    name = folder if rel == "." else f"{folder}/{rel}"
    return name if _in_project(folder) else str(_base(run, folder, run.repo) / rel)


def _at_start(run: Run) -> dict:
    hooks = run.record["hooksAtStart"]
    if hooks is None:
        raise Refusal("no-starting-hooks", "this run has no starting copy of the project's hooks, so nothing can be committed")
    return hooks


# --------------------------------------------------------------------------- #
# Changed hooks, and what a plan may own (L26, L8)
# --------------------------------------------------------------------------- #


def _covers(entry: str, path: str) -> bool:
    """True when an ``ownership`` entry is ``path`` or a folder above it. Letter case does not count, as in the plan."""
    top = entry.rstrip("/").casefold()
    return path.casefold() == top or path.casefold().startswith(f"{top}/")


def changed_hooks(run: Run, worktree: str | os.PathLike[str], plan: Plan | None, task: str | None) -> list[str]:
    """Everything that differs from the starting hooks. A commit is refused unless the list is empty.

    ``core.hooksPath`` stands for a changed setting. A hook file in the project is named by its path there, one outside it by
    its whole path. Content and the right to run it both count. A file that only ``<main>`` had at the start may be missing.
    An entry file that the plan gives to ``task`` may differ. One that it gives to another task may differ only as the
    commit does from which this worktree started. ``task`` is None in the integration worktree.
    The push block's own file does not count, because its loss is reported and never stops a commit (L34).
    """
    hooks = _at_start(run)
    folder, files = hooks["folder"], hooks["files"]
    changed = [] if _locate(run) == (hooks["setting"], folder, hooks["hooksDir"]) else [SETTING]
    base = _base(run, folder, Path(worktree))
    now, copy = _scan(base), _scan(run.dir / "hooks")
    modes = run.deps.os_name != "nt" and (krun_git.setting(run.repo, "core.fileMode") or "true").lower() != "false"
    tracked = _committed(run, run.record["start"]["commit"], folder) if _in_project(folder) else {}
    block = run.record["pushBlock"] or {}
    push_block = block.get("path") if block.get("sha256") else None  # without a hash Kata installed none, and the file is the project's
    for rel in sorted({*files, *now}):
        file, name = now.get(rel), _shown(run, folder, rel)
        if file is None:
            same = _in_project(folder) and name not in tracked
        else:
            same = files.get(rel) == file.digest and not (modes and rel in copy and copy[rel].executable != file.executable)
        if same or (push_block and Path(push_block) == base / rel) or _is_only_a_push_block(run, base, rel):
            continue
        if _in_project(folder) and _is_entry(run, rel, hooks["hooksDir"]) and _may_differ(run, plan, task, name, file, modes):
            continue
        changed.append(name)
    return changed


def _is_only_a_push_block(run: Run, base: Path, rel: str) -> bool:
    """Whether nothing but Kata's own block for some run came, went or was exchanged here. Kata never runs this hook."""
    if base / rel != run.common / "hooks" / krun_pushblock.NAME:
        return False
    found = [place / rel for place in (base, run.dir / "hooks") if os.path.lexists(place / rel)]
    try:
        return all(krun_pushblock.is_block(run.repo, krun_env.read_in(path.parent, path.name)) for path in found)
    except (OSError, Refusal):
        return False


def _may_differ(run: Run, plan: Plan | None, task: str | None, name: str, file: _File | None, modes: bool) -> bool:
    """Whether the plan explains that this hook entry file differs from the starting version."""
    owners = [owner for owner, entries in (plan.ownership if plan else {}).items() if any(_covers(entry, name) for entry in entries)]
    if not owners or task in owners:
        return bool(owners)
    base = run.record["tasks"][task]["attempts"][-1]["base"] if task else run.record["integration"]["commit"]
    merged = _committed(run, base, name).get(name)
    if file is None or merged is None:
        return file is merged
    return file.digest == merged.digest and (not modes or file.executable == merged.executable)


def plan_conflicts(run: Run, plan: Plan) -> list[str]:
    """The files of the hook folder that the plan gives to a task although it may not. ``start-checks`` refuses on them.

    A task may own only hook entry files there. Existing files are named one by one. An entry of the plan at or below the hook
    folder that names no existing file is named itself.
    """
    hooks = _at_start(run)
    folder = hooks["folder"]
    if not _in_project(folder):
        return []
    helpers = [f"{folder}/{rel}" for rel in hooks["files"] if not _is_entry(run, rel, hooks["hooksDir"])]
    found: set[str] = set()
    for entry in (entry for entries in plan.ownership.values() for entry in entries):
        given = [path for path in helpers if _covers(entry, path)]
        found.update(given)
        if not given and _covers(folder, entry.rstrip("/")):
            rel = entry[len(folder) + 1:]
            if entry.endswith("/") or not rel or not _is_entry(run, rel, hooks["hooksDir"]):
                found.add(entry)
    return sorted(found)


# --------------------------------------------------------------------------- #
# Running one hook (L26)
# --------------------------------------------------------------------------- #


def _configured(run: Run) -> dict[str, str]:
    """The commit hooks of the starting copy, in order, each with the file that shows that it exists.

    Doubt counts as present, and what Git then does not find has failed: another letter case, a folder of that name, and
    Husky's script without its generated file in ``_``.
    """
    hooks = _at_start(run)
    places = [""] if hooks["hooksDir"] == "." else [f"{hooks['hooksDir']}/", ""]
    found = {}
    for name in COMMIT_HOOKS:
        endings = ("", ".exe") if run.deps.os_name == "nt" else ("",)
        for wanted in (place + name + ending for place in places for ending in endings):
            rel = next((rel for rel in hooks["files"] if _covers(wanted, rel)), None)
            if rel is not None:
                found[name] = rel
                break
    return found


def _check_copy(run: Run) -> None:
    """Refuse when ``<run>/hooks/`` is not what ``begin`` wrote. A file that Git itself starts may be missing: that hook fails."""
    files, hooks_dir = _at_start(run)["files"], _at_start(run)["hooksDir"]
    now = _scan(run.dir / "hooks")
    wrong = [
        rel for rel in sorted({*files, *now})
        if (now[rel].digest != files.get(rel) if rel in now else not _is_started(run, rel, hooks_dir))
    ]
    if wrong:
        raise Refusal("hook-copy-changed", f"the starting copy of the hooks was changed: {', '.join(wrong)}", wrong)


def _kata_lines(message: bytes) -> list[str]:
    """The ``Kata-*`` lines with the lines that continue them, exactly, except for the newline at the end.

    Any character that some reader takes for a line end starts a line here, and a ``\\r`` stays part of its line.
    """
    found: list[str] = []
    inside = False
    for line in message.decode("utf-8", "surrogateescape").splitlines(keepends=True):
        continues = inside and line[0] in " \t" and bool(line.strip())
        inside = continues or line.lstrip().lower().startswith("kata-")
        if inside:
            found.append(line.removesuffix("\n"))
    return found


def _waived(run: Run, name: str, attempt: str | None) -> bool:
    """One waiver covers one hook, in this run or in the commit of this attempt."""
    scopes = ("run",) if attempt is None else ("run", f"commit:{attempt}")
    return any(
        choice["kind"] == "skip-hook" and choice["name"] == name and choice["scope"] in scopes for choice in run.record["choices"]
    )


def _entry(name: str, digest: str, tree: str, when: str, attempt: str | None) -> dict:
    return {
        "level": "hook", "when": when, "attempt": attempt, "hook": name, "hash": digest, "tree": tree, "exit": None,
        "timedOut": False, "state": "failed", "why": None, "noSample": [],
    }


def _run_one(
    run: Run, worktree: Path, name: str, rel: str, tree: str, message: bytes, when: str, attempt: str | None,
    notes: list[str] | None = None,
) -> tuple[dict, bytes]:
    """Run one hook, or find that it is waived or cannot run. Returns its unstored entry and the message after it."""
    hooks = _at_start(run)
    entry = _entry(name, hooks["files"][rel], tree, when, attempt)
    folder = run.dir / "hooks" / hooks["hooksDir"]
    if _waived(run, name, attempt):
        return {**entry, "state": "waived", "why": "skipped by the operator", "output": ""}, message
    if not (folder / name).is_file() and not (run.deps.os_name == "nt" and (folder / f"{name}.exe").is_file()):
        why = (
            "it cannot run, because the starting copy has no file that Git would start. A link is not copied, the name must be "
            "exact, and Husky's generated files must exist in the main checkout"
        )
        return {**entry, "why": why, "output": ""}, message

    copy = f".kata/COMMIT_EDITMSG-{run.deps.token(16)}" if name != "pre-commit" else None
    args = [] if copy is None else [str(worktree / copy), *(["message"] if name == "prepare-commit-msg" else [])]
    after = message
    try:
        if copy is not None:
            krun_env.write_in(worktree, copy, message, new=True)
        done = krun_sandbox.confined(
            run, worktree, krun_git.hook_argv(run.repo, worktree, folder, name, args),
            krun_env.operator_environ(run.deps.environ), HOOK_TIMEOUT, deps=run.deps, notes=notes,
        )
        why = None
        if done.timed_out:
            why = f"it took longer than {HOOK_TIMEOUT:.0f} seconds"
        elif done.exit != 0:
            why = f"it ended with exit code {done.exit}"
        elif copy is not None:
            after, why = _read_back(worktree, copy, message)
    finally:
        if copy is not None:
            with suppress(OSError, Refusal):  # what the hook did to the file was judged above
                krun_env.remove_in(worktree, copy)
    entry.update(exit=done.exit, timedOut=done.timed_out, why=why, state="failed" if why else "passed")
    return {**entry, "output": done.out + done.err}, message if why else after


def _read_back(worktree: Path, copy: str, message: bytes) -> tuple[bytes, str | None]:
    """The message as the hook left it, or why it cannot be used."""
    try:
        after = krun_env.read_in(worktree, copy)
    except (OSError, Refusal):
        return message, "it removed or replaced the message file"
    if _kata_lines(after) != _kata_lines(message):
        return message, "it changed, added or removed a Kata-* line of the message"
    return after, None


def _store(run: Run, entry: dict) -> dict:
    """Keep an entry as a result with its whole output, and return it with its number and the end of the output."""
    output = entry.pop("output")
    number = krun_record.add_result(run, entry, output)
    return {**entry, "id": number, "output": output[-_SHOWN:]}


# --------------------------------------------------------------------------- #
# Before a commit (L26, L27)
# --------------------------------------------------------------------------- #


def run_hooks(
    run: Run, worktree: str | os.PathLike[str], tree: str, message_file: str | os.PathLike[str], *, attempt: str | None = None
) -> HookResult:
    """Run the commit hooks of the starting copy, confined, against the staged content of ``worktree``.

    ``tree`` is the tree id of its index; another one is refused. ``message_file`` is a file directly in ``<run>/messages/``. When
    every hook passed and a message hook edited its copy, that text replaces it; otherwise it stays as it was. ``attempt`` is
    ``"<task>#<n>"`` for a task commit or ``"<kind>#<n>"`` for one of the conductor, and makes a waiver of scope ``commit:<attempt>`` count. ``changed_hooks`` is the
    caller's to ask first.

    A failing hook gives ``ok`` false. When the sandbox cannot be used, ``Refusal`` comes through. The run is not saved here.
    """
    if attempt is not None and not re.fullmatch(r"[^#\s]+#[1-9][0-9]*", attempt):
        raise ValueError(f"an attempt is written <task>#<n>, not {attempt!r}")
    kept = Path(message_file)
    if kept.parent != run.dir / "messages":
        raise ValueError(f"the message must be a file in {run.dir / 'messages'}")
    folder = Path(worktree)
    configured = _configured(run)
    _check_copy(run)
    staged = krun_git.git(run.repo, "write-tree", worktree=folder).out.strip()
    if staged != tree:
        raise Refusal("staged-tree-changed", f"the staged content is tree {staged}, not {tree}, so no hook ran", (tree, staged))
    before = message = krun_env.read_in(run.dir, f"messages/{kept.name}")
    entries: list[dict] = []
    notes: list[str] = []
    for name, rel in configured.items():
        entry, message = _run_one(run, folder, name, rel, tree, message, "commit", attempt, notes)
        entries.append(_store(run, entry))
        if entry["state"] == "failed":
            return HookResult(False, tree, tuple(entries), tuple(dict.fromkeys(notes)))
    if message != before:
        krun_env.write_in(run.dir, f"messages/{kept.name}", message)
    return HookResult(True, tree, tuple(entries), tuple(dict.fromkeys(notes)))


def skip_question(run: Run, entry: dict) -> Question:
    """What to ask about one hook that failed or was not tested. ``entry`` is from ``run_hooks`` or ``test_hooks``.

    The only options are to stop, and to skip this hook, which is left out where ``choice skip-hook`` would refuse it: later than
    the start for the whole run, and during unattended work.
    """
    hook, attempt = entry["hook"], entry["attempt"]
    options = ["stop"]
    working = any(task["attempts"] for task in run.record["tasks"].values())
    if run.record["attended"] or not working:
        if entry["when"] == "start":
            options.append(f"skip {hook} for this run")
        elif attempt is not None:
            options.append(f"skip {hook} for this one commit of {attempt}")
    lines = [f"The project's {hook} hook {'was not tested' if entry['state'] == 'not tested' else 'failed'}: {entry['why']}."]
    if entry["output"].strip():
        lines.append(f"The end of its output:\n{entry['output'].rstrip()}")
    lines.append("Kata does not know whether the sandbox or the hook's own check is the reason.")
    if len(options) > 1:
        lines.append(f"Skipping {hook} skips everything inside it, such as a secret scan.")
        lines.append(f"To record that the operator chose it: `krun choice --kind skip-hook --name {hook} --scope "
                     f"{'run' if entry['when'] == 'start' else f'commit:{attempt}'} --answer \"<the operator's own words>\"`.")
    return Question("hook-not-passed", "\n".join(lines), options, (hook,))


# --------------------------------------------------------------------------- #
# The test at the start (L27)
# --------------------------------------------------------------------------- #

_COMMENT = "kata hook test"
_HASH = (".py", ".pyi", ".sh", ".bash", ".zsh", ".rb", ".pl", ".r", ".yml", ".yaml", ".toml", ".tf", ".cfg", ".conf", ".mk")
_SLASHES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".java", ".kt", ".swift", ".go", ".rs", ".c", ".h",
            ".cc", ".cpp", ".hpp", ".cs", ".scala", ".dart", ".proto", ".scss", ".less")
_MARKUP = (".md", ".html", ".htm", ".xml", ".svg", ".vue", ".svelte")


def _small_change(rel: str, data: bytes) -> bytes:
    """The content with one comment added at the end, or one empty line for a type without known comments."""
    kind = _kind(rel)
    end = b"\r\n" if b"\r\n" in data else b"\n"
    lines = [""]
    if kind in (".py", ".pyi"):
        lines = ["", "", f"# {_COMMENT}"]  # what formatters want after a function
    elif kind in _HASH:
        lines = [f"# {_COMMENT}"]
    elif kind in _SLASHES:
        lines = [f"// {_COMMENT}"]
    elif kind in _MARKUP:
        lines = [f"<!-- {_COMMENT} -->"]
    elif kind == ".css":
        lines = [f"/* {_COMMENT} */"]
    start = data if not data or data.endswith(b"\n") else data + end
    return start + b"".join(line.encode() + end for line in lines)


def _kind(rel: str) -> str:
    """The type of a file: its ending, or its whole name when it has none."""
    path = PurePosixPath(rel)
    return (path.suffix or path.name).lower()


def _samples(tracked: Iterable[str], plan: Plan) -> tuple[dict[str, str], list[str]]:
    """One tracked file for each type that the plan will edit, an owned one first, and what has none."""
    files = sorted(tracked)
    entries = [entry for owned in plan.ownership.values() for entry in owned]
    wanted: dict[str, None] = {}
    for entry in entries:
        there = [_kind(path) for path in files if _covers(entry, path)]
        wanted.update(dict.fromkeys(there or [entry if entry.endswith("/") else _kind(entry)]))
    files.sort(key=lambda path: not any(_covers(entry, path) for entry in entries))
    found = {kind: next((path for path in files if _kind(path) == kind), None) for kind in wanted}
    return {kind: path for kind, path in found.items() if path}, sorted(kind for kind, path in found.items() if not path)


def _stage_samples(run: Run, worktree: Path, plan: Plan) -> tuple[bool, list[str]]:
    """Stage one small change per type. Returns whether anything is staged, and the types without a sample."""
    listing = krun_git.git(run.repo, "ls-files", "-s", "-z", worktree=worktree).out.split("\0")[:-1]
    tracked = [line.partition("\t")[2] for line in listing if line.startswith("100")]
    samples, missing = _samples(tracked, plan)
    for rel in samples.values():
        krun_env.write_in(worktree, rel, _small_change(rel, krun_env.read_in(worktree, rel)))
    if samples:
        krun_git.git(run.repo, "add", "-f", "--", *samples.values(), worktree=worktree)
    staged = set(krun_git.git(run.repo, "diff", "--cached", "--name-only", "-z", worktree=worktree).out.split("\0")[:-1])
    if others := sorted(staged - set(samples.values())):
        raise Refusal("worktree-not-clean", f"the hook test needs a clean worktree, but this is staged: {', '.join(others)}", others)
    return bool(staged), sorted({*missing, *(kind for kind, rel in samples.items() if rel not in staged)})


def test_hooks(run: Run, plan: Plan, worktree: str | os.PathLike[str]) -> list[dict]:
    """Run each commit hook of the starting copy once, confined, and return one entry per hook, in order.

    ``worktree`` is a recorded throwaway one from the base commit, never ``<main>``. The staged samples and whatever the hooks
    write stay in it. One hook's failure does not stop the next. ``pre-commit`` without any sample is ``not tested``; the message
    hooks get a sample message. Every entry lists in ``noSample`` the types that the plan will edit and the test had no
    file for. A hook that the operator already skipped for this run is ``waived`` and does not run.

    Also puts the states into ``hooksAtStart["states"]``, without saving. Whoever asks about a failed or untested
    hook (``skip_question``) saves first, because ``choice`` reads them.
    """
    folder = Path(worktree)
    if krun_env.lies_in(run.repo, [folder]):
        raise Refusal("hook-test-in-main", "hooks are never tested in the main checkout", (str(folder),))
    configured = _configured(run)
    _check_copy(run)
    entries: list[dict] = []
    if configured:
        sampled, missing = _stage_samples(run, folder, plan)
        tree = krun_git.git(run.repo, "write-tree", worktree=folder).out.strip()
        message = (
            f"chore: test the commit hooks\n\nKata-Run: {run.record['runId']}\nKata-Kind: task\nKata-Attempt: {plan.tasks[0]}#1\n"
        ).encode()
        for name, rel in configured.items():
            if name == "pre-commit" and not sampled and not _waived(run, name, None):
                entry = _entry(name, _at_start(run)["files"][rel], tree, "start", None)
                entry.update(state="not tested", why="no tracked file has a type that the plan will edit", output="")
            else:
                entry, _ = _run_one(run, folder, name, rel, tree, message, "start", None)
            entries.append(_store(run, {**entry, "noSample": missing}))
    _at_start(run)["states"] = {entry["hook"]: entry["state"] for entry in entries}
    return entries


test_hooks.__test__ = False  # not a test, although pytest would take its name for one
