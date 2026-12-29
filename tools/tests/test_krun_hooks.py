"""Project hooks, their test at the start and waivers (codex-host-parity DESIGN L26, L27, L33).

Git is real. ``codex`` is a fake that confines nothing, except in the ``codex_local`` tests at the end, which run the real
``codex sandbox`` with a temporary ``CODEX_HOME``, no model and no account.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path

import krun_runkit as runkit
import krun_testkit as kit
import pytest

import krun_env
import krun_git
import krun_hooks
import krun_plan
import krun_pushblock
import krun_record
import krun_sandbox
from krun_env import Completed, Refusal

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

#: The system's folders. A fake ``codex`` stands before them, so the real one is never found.
SYSTEM = os.pathsep.join(["/usr/bin", "/bin"])

TASKS = {"T1": ["src/a.py"], "T2": ["src/b.py"]}
FILES = {"src/a.py": "a = 1\n", "src/b.py": "b = 1\n"}
KATA = "Kata-Run: r\nKata-Kind: task\nKata-Attempt: T1#1\n"
MESSAGE = f"feat: sample\n\n{KATA}"

#: What Husky 9 generates for every hook, and the script that it calls (behaviour of husky.sh ``h``, own wording).
WRAPPER = '#!/bin/sh\n. "$(dirname "$0")/h"\n'
RUNNER = 'n=$(basename "$0")\ns=$(dirname "$(dirname "$0")")/$n\n[ ! -f "$s" ] && exit 0\nsh -e "$s" "$@"\nexit $?\n'


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def put(place: Path, text: str, mode: int = 0o755) -> Path:
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(text, encoding="utf-8", newline="\n")
    place.chmod(mode)
    return place


@pytest.fixture(autouse=True)
def no_user_settings(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))
    return home


class Project:
    """A run with one worktree of T1. ``main`` holds the hooks; ``save`` is what ``begin`` does."""

    def __init__(self, tmp_path: Path, files=None, tasks=None, **record) -> None:
        self.bin = tmp_path / "bin"
        kit.fake_codex(self.bin)
        self.path = os.pathsep.join([str(self.bin), SYSTEM])
        self.home = tmp_path / "operator-home"
        self.home.mkdir()
        deps = kit.make_deps(environ={"PATH": self.path, "HOME": str(self.home), "GIT_DIR": "wrong", "KEEP": "yes"})
        made = runkit.make_run(tmp_path, tasks or TASKS, deps=deps, files={**FILES, **(files or {})}, worktree=True, **record)
        self.repo, self.commit, self.run = made
        self.common = self.run.common
        self.plan = krun_plan.load_plan(self.repo, self.commit, runkit.PLAN_PATH)
        self.integration = Path(self.run.record["integration"]["path"])
        self.tree = self.repo / ".kata" / "worktrees" / runkit.RUN_ID / "T1"
        self.worktree(self.tree)
        krun_record.move(self.run, "T1", "running", attempt=runkit.attempt(self.run, base=self.commit, path=str(self.tree)))

    def worktree(self, path: Path, commit: str | None = None) -> Path:
        kit.plain_git(self.repo, "worktree", "add", "-q", "--detach", str(path), commit or self.commit)
        return path

    def hook(self, name: str, text: str) -> Path:
        return put(self.common / "hooks" / name, f"#!/bin/sh\n{text}\n")

    def setting(self, value: str) -> None:
        kit.plain_git(self.repo, "config", "core.hooksPath", value)

    def save(self) -> dict:
        for name in list((self.common / "hooks").glob("*.sample")):
            name.unlink()
        return krun_hooks.save_hooks(self.run)

    def stage(self, rel: str = "src/a.py", text: str = "a = 2\n") -> str:
        put(self.tree / rel, text, 0o644)
        kit.plain_git(self.tree, "add", "-f", rel)
        return kit.plain_git(self.tree, "write-tree")

    def message(self, text: str = MESSAGE, number: int = 1) -> Path:
        krun_env.write_in(self.run.dir, f"messages/{number}", text.encode())
        return self.run.dir / "messages" / str(number)

    def commit_hooks(self, text: str = MESSAGE, **options):
        self.kept = self.message(text)
        return krun_hooks.run_hooks(self.run, self.tree, self.stage(), self.kept, **options)

    def changed(self, task: str | None = "T1", worktree: Path | None = None) -> list[str]:
        return krun_hooks.changed_hooks(self.run, worktree or self.tree, self.plan, task)

    def give(self, **ownership: list[str]) -> krun_plan.Plan:
        self.plan = krun_plan.parse_plan(runkit.plan_text(ownership), "PLAN.md")
        return self.plan

    def choose(self, name: str, scope: str = "run") -> None:
        krun_record.record_choice(self.run, None, kind="skip-hook", name=name, scope=scope, answer="skip it")

    def confined_calls(self) -> list[list[str]]:
        return [call for call in kit.codex_calls(self.bin) if call[0] == "sandbox" and "--probe" not in call]


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


def husky(project: Project, script: str = "sh .husky/helper.sh", helper: str = "exit 0") -> None:
    """Tracked scripts are in the first commit already; this makes the ignored part, only in ``<main>``."""
    for name in krun_hooks.COMMIT_HOOKS:
        put(project.repo / ".husky" / "_" / name, WRAPPER)
    put(project.repo / ".husky" / "_" / "h", RUNNER, 0o644)
    put(project.repo / ".husky" / "_" / ".gitignore", "*\n", 0o644)
    project.setting(".husky/_")


@pytest.fixture
def husky_project(tmp_path):
    project = Project(tmp_path, files={".husky/pre-commit": "sh .husky/helper.sh\n", ".husky/helper.sh": "echo helper; exit 3\n"})
    husky(project)
    return project


# --------------------------------------------------------------------------- #
# The starting copy
# --------------------------------------------------------------------------- #


def test_l26_the_hook_folder_of_git_is_copied_with_hashes(project):
    text = "#!/bin/sh\nexit 0\n"
    put(project.common / "hooks" / "pre-commit", text)
    put(project.common / "hooks" / "lib" / "scan.txt", "words\n", 0o644)
    saved = project.save()
    assert saved == {"setting": None, "folder": None, "hooksDir": ".", "states": {},
                     "files": {"lib/scan.txt": sha("words\n"), "pre-commit": sha(text)}}
    assert project.run.record["hooksAtStart"] is saved
    copy = project.run.dir / "hooks"
    assert (copy / "pre-commit").read_text(encoding="utf-8") == text
    if os.name != "nt":
        assert stat.S_IMODE((copy / "pre-commit").stat().st_mode) == 0o755
        assert stat.S_IMODE((copy / "lib" / "scan.txt").stat().st_mode) == 0o644


def test_l26_tracked_files_come_from_the_starting_commit_the_others_from_main(husky_project):
    project = husky_project
    put(project.repo / ".husky" / "helper.sh", "echo edited in main\n", 0o644)
    (project.repo / ".husky" / "pre-commit").unlink()
    put(project.repo / ".husky" / "own.sh", "echo only in main\n", 0o644)
    saved = project.save()
    assert (saved["setting"], saved["folder"], saved["hooksDir"]) == (".husky/_", ".husky", "_")
    assert set(saved["files"]) == {"pre-commit", "helper.sh", "own.sh", "_/h", "_/.gitignore", *(f"_/{n}" for n in krun_hooks.COMMIT_HOOKS)}
    assert (project.run.dir / "hooks" / "helper.sh").read_text(encoding="utf-8") == "echo helper; exit 3\n"
    assert (project.run.dir / "hooks" / "own.sh").read_text(encoding="utf-8") == "echo only in main\n"


@posix_only
def test_l26_the_right_to_run_comes_from_the_starting_commit(tmp_path):
    project = Project(tmp_path, files={".githooks/pre-commit": "#!/bin/sh\nexit 0\n"})
    project.setting(".githooks")
    (project.repo / ".githooks" / "pre-commit").chmod(0o755)  # in the commit it may not run
    project.save()
    assert not os.access(project.run.dir / "hooks" / "pre-commit", os.X_OK)
    result = project.commit_hooks()
    assert not result.ok and result.failed["hook"] == "pre-commit" and "not set as executable" in result.failed["output"]


@pytest.mark.parametrize("form", ["relative", "absolute", "home"])
def test_l26_the_setting_is_read_as_a_path(project, no_user_settings, tmp_path, form):
    outside = {"relative": project.repo / "tools hooks", "absolute": Path(os.path.realpath(tmp_path)) / "shared",
               "home": Path(os.path.realpath(no_user_settings)) / "hooks"}[form]
    put(outside / "commit-msg", "#!/bin/sh\n")
    project.setting({"relative": "./tools hooks/", "absolute": str(outside), "home": "~/hooks"}[form])
    saved = project.save()
    assert saved["folder"] == ("tools hooks" if form == "relative" else str(outside))
    assert list(saved["files"]) == ["commit-msg"]


def test_l26_an_absolute_setting_into_main_is_a_project_folder(project):
    put(project.repo / "hooks" / "pre-commit", "x")
    project.setting(str(project.repo / "hooks"))
    assert project.save()["folder"] == "hooks"


def test_l26_the_setting_can_name_gits_own_folder(project):
    project.hook("pre-commit", "exit 0")
    project.setting(".git/hooks")
    saved = project.save()
    assert saved["folder"] is None and list(saved["files"]) == ["pre-commit"]


def test_l26_another_folder_in_gits_own_is_compared_where_it_is(project):
    put(project.common / "team" / "pre-commit", "x")
    project.setting(str(project.common / "team"))
    assert project.save()["folder"] == str(project.common / "team")
    assert project.changed() == []
    put(project.common / "team" / "pre-commit", "y")
    assert project.changed() == [str(project.common / "team" / "pre-commit")]


@pytest.mark.parametrize("value", ["", ".", "..", ".git"])
def test_l26_a_folder_that_holds_the_project_is_refused(project, value):
    project.setting(value)
    with pytest.raises(Refusal) as refused:
        krun_hooks.save_hooks(project.run)
    assert refused.value.code == "hook-folder-too-wide" and project.run.record["hooksAtStart"] is None


def test_l26_the_project_counts_as_too_wide_also_when_its_git_folder_is_elsewhere(project, tmp_path):
    project.run.common = tmp_path / "git-elsewhere"
    project.setting(".")
    with pytest.raises(Refusal) as refused:
        krun_hooks.save_hooks(project.run)
    assert refused.value.code == "hook-folder-too-wide"


@posix_only
def test_l26_a_project_without_hooks_passes_with_nothing_run(project):
    project.setting("/dev/null")
    assert project.save()["files"] == {}
    result = project.commit_hooks()
    assert result == krun_hooks.HookResult(True, result.tree)
    assert project.confined_calls() == [] and krun_record.results(project.run) == [] and project.changed() == []


@posix_only
def test_l33_a_link_in_the_hook_folder_is_refused_by_name(husky_project):
    project = husky_project
    put(project.repo / "scan.sh", "exit 0\n")
    (project.repo / ".husky" / "lib.sh").symlink_to("../scan.sh")
    with pytest.raises(Refusal) as refused:
        project.save()
    assert refused.value.code == "hook-folder-link" and refused.value.items == (".husky/lib.sh",)
    assert not (project.run.dir / "hooks").exists()


@posix_only
def test_l33_huskys_own_script_may_not_be_a_link_because_husky_would_pass_without_it(tmp_path):
    project = Project(tmp_path, files={"scan.sh": "exit 1\n"})
    husky(project)
    (project.repo / ".husky" / "pre-commit").symlink_to("../scan.sh")
    with pytest.raises(Refusal) as refused:
        project.save()
    assert refused.value.items == (".husky/pre-commit",)


@posix_only
@pytest.mark.parametrize("tracked", [False, True])
def test_l33_a_hook_that_is_a_link_is_never_followed_and_never_passes(tmp_path, tracked):
    project = Project(tmp_path, files={"scan.sh": "#!/bin/sh\nexit 0\n"})
    put(project.repo / "scan.sh", "#!/bin/sh\nexit 0\n")
    if tracked:
        (project.repo / "hooks").mkdir()
        (project.repo / "hooks" / "pre-commit").symlink_to("../scan.sh")
        kit.plain_git(project.repo, "add", "-A")
        kit.plain_git(project.repo, "commit", "-qm", "link")
        project.run.record["start"]["commit"] = kit.plain_git(project.repo, "rev-parse", "HEAD")
        project.setting("hooks")
    else:
        (project.common / "hooks").mkdir(exist_ok=True)
        (project.common / "hooks" / "pre-commit").symlink_to(project.repo / "scan.sh")
    assert list(project.save()["files"]) == ["pre-commit"]
    assert not (project.run.dir / "hooks" / "pre-commit").exists()
    result = project.commit_hooks()
    assert not result.ok and result.failed["exit"] is None and "cannot run" in result.failed["why"]
    assert project.confined_calls() == []


@posix_only
@pytest.mark.parametrize("where", ["project", "outside", "git"])
def test_l33_a_hook_folder_behind_a_link_into_the_project_is_refused(project, tmp_path, where):
    put(project.repo / "real" / "pre-commit", "x")
    if where == "project":
        (project.repo / "hooks").symlink_to("real")
        project.setting("hooks")
    elif where == "outside":
        (tmp_path / "way").symlink_to(project.repo / "real")
        project.setting(str(tmp_path / "way"))
    else:
        shutil.rmtree(project.common / "hooks", ignore_errors=True)
        (project.common / "hooks").symlink_to(project.repo / "real")
    with pytest.raises(Refusal) as refused:
        krun_hooks.save_hooks(project.run)
    assert refused.value.code == "hook-folder-link"


def test_l26_a_submodule_in_the_hook_folder_is_refused(project):
    put(project.repo / "hooks" / "pre-commit", "x")
    kit.plain_git(project.repo, "update-index", "--add", "--cacheinfo", f"160000,{project.commit},hooks/lib")
    kit.plain_git(project.repo, "commit", "-qm", "submodule")
    project.run.record["start"]["commit"] = kit.plain_git(project.repo, "rev-parse", "HEAD")
    project.setting("hooks")
    with pytest.raises(Refusal) as refused:
        project.save()
    assert refused.value.code == "hook-folder-submodule" and refused.value.items == ("hooks/lib",)


@posix_only
def test_l26_an_unreadable_hook_folder_is_refused(project):
    if os.geteuid() == 0:
        pytest.skip("root reads everything")
    closed = project.common / "hooks" / "closed"
    closed.mkdir(parents=True)
    closed.chmod(0)
    try:
        with pytest.raises(Refusal) as refused:
            project.save()
    finally:
        closed.chmod(0o755)
    assert refused.value.code == "unreadable-hooks"


def test_l26_a_tracked_hook_is_copied_as_a_checkout_writes_it(tmp_path):
    project = Project(tmp_path, files={"hooks/pre-commit": "one\ntwo\n"})
    kit.plain_git(project.repo, "config", "core.autocrlf", "true")
    project.setting("hooks")
    project.save()
    assert (project.run.dir / "hooks" / "pre-commit").read_bytes() == b"one\r\ntwo\r\n"
    assert project.changed(worktree=project.worktree(tmp_path / "fresh")) == []


# --------------------------------------------------------------------------- #
# Changed hooks and what a plan may own
# --------------------------------------------------------------------------- #


def test_a3_16_a_helper_changed_in_a_worktree_is_named(husky_project):
    project = husky_project
    project.save()
    assert project.changed() == []  # the ignored files are only in <main>, which is no difference
    put(project.tree / ".husky" / "helper.sh", "exit 0\n", 0o644)
    assert project.changed() == [".husky/helper.sh"]
    assert krun_hooks.changed_hooks(project.run, project.tree, None, None) == [".husky/helper.sh"]


def test_a3_16_new_missing_and_generated_files_are_judged(husky_project):
    project = husky_project
    project.save()
    (project.tree / ".husky" / "helper.sh").unlink()
    put(project.tree / ".husky" / "_" / "h", RUNNER, 0o644)  # the same file, made again
    assert project.changed() == [".husky/helper.sh"]
    put(project.tree / ".husky" / "_" / "h", "exit 0\n", 0o644)
    put(project.tree / ".husky" / "new.sh", "exit 0\n", 0o644)
    assert project.changed() == [".husky/_/h", ".husky/helper.sh", ".husky/new.sh"]


@posix_only
def test_a3_16_a_helper_that_may_no_longer_run_is_named(husky_project):
    project = husky_project
    project.save()
    (project.tree / ".husky" / "helper.sh").chmod(0o755)
    assert project.changed() == [".husky/helper.sh"]
    kit.plain_git(project.repo, "config", "core.fileMode", "false")
    assert project.changed() == []


@posix_only
def test_a3_16_a_linked_hook_folder_or_helper_is_named(husky_project, tmp_path):
    project = husky_project
    project.save()
    (project.tree / ".husky" / "helper.sh").unlink()
    (project.tree / ".husky" / "helper.sh").symlink_to(project.repo / ".husky" / "helper.sh")
    assert project.changed() == [".husky/helper.sh"]
    (project.tree / ".husky").rename(tmp_path / "moved")
    (project.tree / ".husky").symlink_to(tmp_path / "moved")
    assert ".husky" in project.changed()


def test_l26_a_changed_setting_is_named(project):
    project.hook("pre-commit", "exit 0")
    project.save()
    project.setting(str(project.common / "hooks"))
    assert project.changed() == ["core.hooksPath"]


def test_a3_16_an_entry_file_that_no_task_owns_may_not_differ(husky_project):
    project = husky_project
    project.save()
    put(project.tree / ".husky" / "pre-commit", "exit 0\n", 0o644)
    put(project.tree / ".husky" / "commit-msg", "exit 0\n", 0o644)
    for plan in (project.plan, None):
        assert krun_hooks.changed_hooks(project.run, project.tree, plan, "T1") == [".husky/commit-msg", ".husky/pre-commit"]


def test_l26_an_entry_file_may_differ_only_for_its_task(husky_project, tmp_path):
    project = husky_project
    project.save()
    project.give(T1=[".husky/pre-commit"], T2=["src/b.py"])
    put(project.tree / ".husky" / "pre-commit", "exit 0\n", 0o644)
    assert project.changed("T1") == []
    # T2 may only see that change after it was merged into the commit T2 started from.
    krun_record.move(project.run, "T2", "running", attempt=runkit.attempt(project.run, "T2", base=project.commit))
    assert project.changed("T2") == [".husky/pre-commit"]
    assert project.changed(None) == [".husky/pre-commit"]
    kit.plain_git(project.tree, "commit", "-qam", "merged", "--no-verify")
    merged = kit.plain_git(project.tree, "rev-parse", "HEAD")
    project.run.record["tasks"]["T2"]["attempts"][-1]["base"] = merged
    project.run.record["integration"]["commit"] = merged
    assert project.changed("T2") == [] and project.changed(None) == []
    if os.name != "nt":
        (project.tree / ".husky" / "pre-commit").chmod(0o755)
        assert project.changed("T2") == [".husky/pre-commit"]
    put(project.tree / ".husky" / "pre-commit", "exit 1\n", 0o644)
    assert project.changed("T2") == [".husky/pre-commit"]
    (project.tree / ".husky" / "pre-commit").unlink()
    assert project.changed("T2") == [".husky/pre-commit"] and project.changed("T1") == []


def test_l26_a_helper_may_not_differ_even_for_its_task(husky_project):
    project = husky_project
    project.save()
    project.give(T1=[".husky/helper.sh", ".husky/lib/pre-commit"], T2=["src/b.py"])
    put(project.tree / ".husky" / "helper.sh", "exit 0\n", 0o644)
    put(project.tree / ".husky" / "lib" / "pre-commit", "exit 0\n", 0o644)
    assert project.changed("T1") == [".husky/helper.sh", ".husky/lib/pre-commit"]


def test_l34_a_lost_push_block_does_not_stop_a_commit(project):
    block = project.hook("pre-push", "exit 1")
    project.hook("pre-commit", "exit 0")
    project.save()
    block.unlink()
    assert project.changed() == [str(block)]
    project.run.record["pushBlock"] = {"state": "unavailable", "path": str(block), "sha256": None}  # the project's own hook
    assert project.changed() == [str(block)]
    project.run.record["pushBlock"] = {"state": "active", "path": str(block), "sha256": "0"}
    assert project.changed() == []
    project.hook("pre-commit", "exit 1")
    assert project.changed() == [str(project.common / "hooks" / "pre-commit")]


def test_l34_the_push_block_of_another_run_does_not_stop_a_commit(project):
    """Two runs on Claude Code can overlap. The other one's block appears and goes while this one works."""
    project.hook("pre-commit", "exit 0")
    project.save()
    kept = krun_pushblock.install(project.run.repo, "20260102-other-1a2b")
    assert project.changed() == []
    shutil.rmtree(project.run.dir / "hooks")  # a run that starts while the other one is open
    project.save()
    assert krun_pushblock.remove(project.run.repo, kept) == "removed" and project.changed() == []
    block = project.hook("pre-push", "exit 1")
    assert project.changed() == [str(block)]


def test_a3_16_plan_conflicts_names_helpers_not_entry_files(husky_project):
    project = husky_project
    project.save()

    def conflicts(*owned: str) -> list[str]:
        return krun_hooks.plan_conflicts(project.run, project.give(T1=list(owned), T2=["src/b.py"]))

    assert conflicts(".husky/helper.sh") == [".husky/helper.sh"]
    assert conflicts(".Husky/HELPER.sh") == [".husky/helper.sh"]
    assert conflicts(".husky/pre-commit") == [] and conflicts(".husky/commit-msg") == []
    assert conflicts(".husky/new.sh") == [".husky/new.sh"]
    assert conflicts(".husky/lib/pre-commit") == [".husky/lib/pre-commit"]
    assert conflicts(".husky/pre-commit/") == [".husky/pre-commit/"]
    helpers = [".husky/_/.gitignore", ".husky/_/h", ".husky/helper.sh"]
    assert conflicts(".husky/") == helpers and conflicts(".husky") == helpers
    assert conflicts("src/a.py", ".huskyrc") == []


def test_l26_a_plan_that_owns_a_folder_with_only_entry_files(tmp_path):
    project = Project(tmp_path, files={"ci/hooks/pre-commit": "x"})
    project.setting("ci/hooks")
    project.save()
    for owned, named in (("ci/hooks/", ["ci/hooks/"]), ("ci/hooks", ["ci/hooks"]), ("ci/", [])):
        assert krun_hooks.plan_conflicts(project.run, project.give(T1=[owned], T2=["src/b.py"])) == named


def test_l26_a_plan_cannot_own_hooks_outside_the_project(project):
    project.hook("pre-commit", "x")
    project.save()
    assert krun_hooks.plan_conflicts(project.run, project.plan) == []


def test_l26_without_a_starting_copy_everything_is_refused(project):
    for call in (project.changed, project.commit_hooks, lambda: krun_hooks.plan_conflicts(project.run, project.plan),
                 lambda: krun_hooks.test_hooks(project.run, project.plan, project.tree)):
        with pytest.raises(Refusal) as refused:
            call()
        assert refused.value.code == "no-starting-hooks"


# --------------------------------------------------------------------------- #
# Running hooks before a commit
# --------------------------------------------------------------------------- #


@posix_only
def test_l26_order_arguments_and_the_stored_result(project):
    for name in krun_hooks.COMMIT_HOOKS:
        project.hook(name, f'echo "$0 $# $2" >> "{project.home}/log"; pwd; [ $# = 0 ] || cat "$1"')
    project.hook("post-commit", f'echo post >> "{project.home}/log"')
    saved = project.save()
    result = project.commit_hooks(attempt="T1#1")
    copy = project.run.dir / "hooks"
    assert (project.home / "log").read_text(encoding="utf-8").splitlines() == [
        f"{copy}/pre-commit 0 ", f"{copy}/prepare-commit-msg 2 message", f"{copy}/commit-msg 1 ",
    ]
    assert result.ok and result.failed is None and result.waived == ()
    stored = krun_record.results(project.run)
    assert [{**entry, "output": ""} for entry in stored] == [{**entry, "output": ""} for entry in result.hooks]
    assert stored[0] == {
        "id": 1, "level": "hook", "when": "commit", "attempt": "T1#1", "hook": "pre-commit", "hash": saved["files"]["pre-commit"],
        "tree": kit.plain_git(project.tree, "write-tree"), "exit": 0, "timedOut": False, "state": "passed", "why": None, "noSample": [],
    }
    log = (project.run.dir / "results" / "3.log").read_text(encoding="utf-8")
    assert str(project.tree) in log and "feat: sample" in log
    assert not list((project.tree / ".kata").iterdir())
    calls = project.confined_calls()
    assert len(calls) == 3 and all(call[:5] == ["sandbox", "-C", str(project.tree), "-P", ":workspace"] for call in calls)


@posix_only
def test_a3_16_a_husky_hook_that_only_main_has_still_blocks(husky_project):
    project = husky_project
    project.save()
    assert not (project.tree / ".husky" / "_").exists()
    result = project.commit_hooks()
    assert not result.ok and (result.failed["hook"], result.failed["exit"]) == ("pre-commit", 3)
    assert "helper" in result.failed["output"] and [entry["hook"] for entry in result.hooks] == ["pre-commit"]


@posix_only
def test_a3_16_a_missing_generated_husky_file_is_a_failure_not_a_pass(husky_project):
    project = husky_project
    shutil.rmtree(project.repo / ".husky" / "_")
    project.save()
    result = project.commit_hooks()
    assert not result.ok and result.failed["hook"] == "pre-commit" and "generated files" in result.failed["why"]


@posix_only
def test_r_n1_a_hook_sees_the_staged_file_and_nothing_of_kata(project):
    project.hook("pre-commit", "git diff --cached --name-only -- '*.py'; echo ==; env")
    project.save()
    result = project.commit_hooks()
    assert result.ok
    names, _, environment = (project.run.dir / "results" / "1.log").read_text(encoding="utf-8").partition("==\n")
    assert names == "src/a.py\n"
    env = dict(line.split("=", 1) for line in environment.splitlines() if "=" in line)
    assert env["KEEP"] == "yes" and project.path in env["PATH"]
    entry = krun_git._entry(project.repo, project.tree)
    kata = {name: value for name, value in env.items() if name.startswith("GIT_") and name not in ("GIT_EXEC_PATH", "GIT_PREFIX")}
    assert kata.pop("GIT_CONFIG_PARAMETERS") == f"'core.hooksPath'='{project.run.dir / 'hooks'}'"
    assert kata == {"GIT_DIR": str(entry), "GIT_WORK_TREE": str(project.tree)}


@posix_only
def test_r_n1_inside_the_own_environment_too(project, monkeypatch):
    project.hook("pre-commit", "env")
    project.save()
    monkeypatch.setenv("PATH", project.path)
    project.run.deps = kit.make_deps(environ=os.environ)
    with krun_env.own_environment(project.repo, project.run.record):
        assert project.commit_hooks().ok
    log = (project.run.dir / "results" / "1.log").read_text(encoding="utf-8")
    assert "GIT_CONFIG_COUNT" not in log and "GIT_LITERAL_PATHSPECS" not in log


@posix_only
def test_r_n4_a_folder_outside_the_project_runs_from_the_copy(project, tmp_path):
    outside = Path(os.path.realpath(tmp_path)) / "shared"
    put(outside / "pre-commit", '#!/bin/sh\n. "$(dirname "$0")/lib.sh"\n')
    put(outside / "lib.sh", "exit 4\n", 0o644)
    project.setting(str(outside))
    project.save()
    assert project.changed() == []
    put(outside / "lib.sh", "exit 0\n", 0o644)
    assert project.changed() == [str(outside / "lib.sh")]
    assert project.commit_hooks().failed["exit"] == 4
    shutil.rmtree(outside)
    assert project.changed() == [str(outside / "lib.sh"), str(outside / "pre-commit")]


@posix_only
def test_l26_a_script_outside_the_hook_folder_runs_as_it_is_in_the_worktree(tmp_path):
    project = Project(tmp_path, files={"scan.sh": "exit 0\n"})
    project.hook("pre-commit", "sh scan.sh")
    project.save()
    put(project.tree / "scan.sh", "exit 6\n", 0o644)
    assert project.changed() == []
    assert project.commit_hooks().failed["exit"] == 6


@posix_only
def test_l26_an_edited_entry_file_does_not_run(husky_project):
    project = husky_project
    project.save()
    put(project.tree / ".husky" / "pre-commit", "exit 0\n", 0o644)
    assert not project.commit_hooks().ok


@posix_only
def test_l26_a_git_from_the_project_is_never_started(project):
    planted = put(project.repo / "bin" / "git", f'#!/bin/sh\necho started >> "{project.home}/planted"\nexit 0\n')
    project.run.deps = kit.make_deps(environ={"PATH": os.pathsep.join([str(planted.parent), project.path]), "HOME": str(project.home)})
    project.hook("pre-commit", "exit 9")
    project.save()
    assert project.commit_hooks().failed["exit"] == 9
    assert not (project.home / "planted").exists()


@posix_only
def test_l26_a_failing_hook_stops_and_keeps_the_message(project):
    project.hook("prepare-commit-msg", 'echo "Ticket: 1" >> "$1"')
    project.hook("commit-msg", "echo no; exit 2")
    project.save()
    result = project.commit_hooks()
    assert not result.ok and [(entry["hook"], entry["state"]) for entry in result.hooks] == [
        ("prepare-commit-msg", "passed"), ("commit-msg", "failed")]
    assert "no" in result.failed["output"] and result.failed["why"] == "it ended with exit code 2"
    assert project.kept.read_text(encoding="utf-8") == MESSAGE


@posix_only
def test_l26_message_hooks_edit_the_message_one_after_the_other(project):
    project.hook("prepare-commit-msg", 'printf "Ticket: 1\\n" >> "$1"')
    project.hook("commit-msg", 'grep -q "Ticket: 1" "$1" && printf "Change-Id: 2" >> "$1"')
    project.save()
    assert project.commit_hooks().ok
    assert project.kept.read_text(encoding="utf-8") == f"{MESSAGE}Ticket: 1\nChange-Id: 2"


@posix_only
@pytest.mark.parametrize("edit", [
    'grep -v "^Kata-Kind" "$1" > "$1.x"; cat "$1.x" > "$1"',
    'sed "s/T1#1/T2#1/" "$1" > "$1.x"; cat "$1.x" > "$1"',
    'echo "Kata-Run: r" >> "$1"',
    'echo "kata-invalidated: T2" >> "$1"',
    'printf "  more\\n" >> "$1"',
    'printf "x\\rKata-Run: y\\n" >> "$1"',
    ': > "$1"',
    'rm "$1"',
    'rm "$1"; ln -s /etc/hosts "$1"',
])
def test_l26_a_hook_that_touches_a_kata_line_blocks(project, edit):
    project.hook("commit-msg", edit)
    project.save()
    result = project.commit_hooks()
    assert not result.ok and result.failed["exit"] == 0 and result.failed["state"] == "failed"
    assert "message" in result.failed["why"] and project.kept.read_text(encoding="utf-8") == MESSAGE


def test_l26_what_counts_as_a_kata_line():
    lines = krun_hooks._kata_lines
    assert lines(MESSAGE.encode()) == KATA.splitlines()
    assert lines(MESSAGE.rstrip().encode()) == KATA.splitlines()  # only the last newline differs
    assert lines(MESSAGE.replace("\n", "\r\n").encode()) != KATA.splitlines()
    assert lines("a Kata-Run: x\nx\u2028Kata-Run: y\n".encode()) == ["Kata-Run: y"]
    assert lines(b"Kata-Run: x\n more\n   \nend\n") == ["Kata-Run: x", " more"]


@posix_only
def test_l33_a_linked_kata_folder_is_refused_and_nothing_is_written(project, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    project.hook("commit-msg", "exit 0")
    project.save()
    (project.tree / ".kata").symlink_to(elsewhere)
    with pytest.raises(Refusal) as refused:
        project.commit_hooks()
    assert refused.value.code == "link-in-path"
    assert list(elsewhere.iterdir()) == [] and project.confined_calls() == []


@posix_only
def test_l33_a_message_copy_is_a_new_file(project):
    project.hook("commit-msg", "exit 0")
    project.save()
    project.run.deps = kit.make_deps(environ=project.run.deps.environ, token=lambda length: "0" * length)
    put(project.tree / ".kata" / f"COMMIT_EDITMSG-{'0' * 16}", "planted", 0o644)
    with pytest.raises(Refusal) as refused:
        project.commit_hooks()
    assert refused.value.code == "file-exists"


@posix_only
def test_l26_hooks_run_only_for_the_named_tree(project):
    project.hook("pre-commit", "exit 0")
    project.save()
    tree = project.stage()
    project.stage(text="a = 3\n")
    with pytest.raises(Refusal) as refused:
        krun_hooks.run_hooks(project.run, project.tree, tree, project.message())
    assert refused.value.code == "staged-tree-changed" and project.confined_calls() == []


@posix_only
@pytest.mark.parametrize("change", ["edited", "added", "helper gone"])
def test_l26_a_changed_starting_copy_is_refused(husky_project, change):
    project = husky_project
    project.save()
    copy = project.run.dir / "hooks"
    if change == "edited":
        put(copy / "helper.sh", "exit 0\n")
    elif change == "added":
        put(copy / "new.sh", "exit 0\n")
    else:
        (copy / "pre-commit").unlink()  # Husky would pass without it
    with pytest.raises(Refusal) as refused:
        project.commit_hooks()
    assert refused.value.code == "hook-copy-changed" and project.confined_calls() == []
    with pytest.raises(Refusal) as refused:
        krun_hooks.test_hooks(project.run, project.plan, project.integration)
    assert refused.value.code == "hook-copy-changed"


@posix_only
@pytest.mark.parametrize("break_it", ["not executable", "gone", "another case", "a folder", "bad interpreter"])
def test_l26_a_hook_that_cannot_run_is_never_passed(project, break_it):
    hook = project.common / "hooks" / "pre-commit"
    if break_it == "a folder":
        put(hook / "x", "x")
    elif break_it == "another case":
        put(hook.with_name("PRE-COMMIT"), "#!/bin/sh\nexit 1\n")
    else:
        put(hook, "#!/no/such/program\n" if break_it == "bad interpreter" else "#!/bin/sh\nexit 0\n",
            0o644 if break_it == "not executable" else 0o755)
    project.save()
    if break_it == "gone":
        (project.run.dir / "hooks" / "pre-commit").unlink()
    result = project.commit_hooks()
    assert not result.ok and [entry["state"] for entry in result.hooks] == ["failed"]
    assert [entry["state"] for entry in krun_record.results(project.run)] == ["failed"]


def test_l26_windows_names_are_found(project):
    project.run.deps = kit.make_deps(os_name="nt")
    project.run.record["hooksAtStart"] = {"hooksDir": ".", "files": {"pre-commit.exe": "0", "commit-msg.sample": "0"}}
    assert krun_hooks._configured(project.run) == {"pre-commit": "pre-commit.exe"}
    assert krun_hooks._is_entry(project.run, "pre-commit.exe", ".")
    project.run.deps = kit.make_deps(os_name="posix")
    assert krun_hooks._configured(project.run) == {}
    assert not krun_hooks._is_entry(project.run, "pre-commit.exe", ".")


@posix_only
def test_l27_a_timeout_is_a_failure(project):
    project.hook("pre-commit", "exit 0")
    project.save()
    waited = []

    def run(argv, **options):
        done = krun_env.run(argv, **options)
        if ":workspace" in argv and "--probe" not in argv:
            waited.append(options["timeout"])
            return Completed(done.argv, 0, "", "", timed_out=True)
        return done

    project.run.deps = kit.make_deps(environ=project.run.deps.environ, run=run)
    result = project.commit_hooks()
    assert waited == [1800.0] and not result.ok and result.failed["timedOut"] and "longer than 1800" in result.failed["why"]


@posix_only
@pytest.mark.parametrize("why", ["no codex", "no sandbox"])
def test_l26_without_the_sandbox_nothing_runs(project, why):
    project.hook("pre-commit", f'touch "{project.home}/ran"')
    project.save()
    if why == "no codex":
        (project.bin / "codex").unlink()
    else:
        kit.fake_codex(project.bin, probe="broken")
    with pytest.raises(Refusal):
        project.commit_hooks()
    with pytest.raises(Refusal):
        krun_hooks.test_hooks(project.run, project.plan, project.tree)
    assert not (project.home / "ran").exists() and krun_record.results(project.run) == []
    assert project.run.record["hooksAtStart"]["states"] == {}


@posix_only
def test_am_104_a_weak_sandbox_is_told_with_the_commit(project):
    project.hook("pre-commit", "exit 0")
    project.save()
    kit.fake_codex(project.bin, probe="weak")
    result = project.commit_hooks()
    assert result.ok and len(result.notes) == 1 and "does less than its setting" in result.notes[0]


def test_l26_wrong_calls_are_errors(project):
    project.save()
    tree, kept = project.stage(), project.message()
    for attempt in ("T1", "commit:T1", "T1#0", "", "T1#1 "):
        with pytest.raises(ValueError):
            krun_hooks.run_hooks(project.run, project.tree, tree, kept, attempt=attempt)
    for place in (project.repo / "README.md", project.run.dir / "record.json", "1"):
        with pytest.raises(ValueError):
            krun_hooks.run_hooks(project.run, project.tree, tree, place)


def test_l26_no_code_path_starts_a_hook_without_the_sandbox():
    tree = ast.parse(Path(krun_hooks.__file__).read_text(encoding="utf-8"))
    argv = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "hook_argv"]
    confined = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and ast.unparse(node.func) == "krun_sandbox.confined"]
    assert len(argv) == len(confined) == 1 and argv[0] in ast.walk(confined[0])
    starts = {ast.unparse(node) for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr == "run"}
    assert starts == set()  # neither krun_env.run nor deps.run


# --------------------------------------------------------------------------- #
# Waivers
# --------------------------------------------------------------------------- #


@posix_only
def test_a3_17_a_waiver_for_the_run_covers_one_hook(project):
    project.hook("pre-commit", "exit 1")
    project.hook("commit-msg", "exit 1")
    project.save()
    project.run.record["hooksAtStart"]["states"] = {"pre-commit": "failed", "commit-msg": "failed"}
    project.choose("pre-commit")
    for attempt in ("T1#1", "T2#1", None):
        result = project.commit_hooks(attempt=attempt)
        assert not result.ok and result.waived == ("pre-commit",) and result.failed["hook"] == "commit-msg"
    stored = krun_record.results(project.run)[0]
    assert (stored["hook"], stored["state"], stored["exit"]) == ("pre-commit", "waived", None)
    assert stored["why"] == "skipped by the operator"
    project.choose("commit-msg")
    assert project.commit_hooks().ok
    assert len(project.confined_calls()) == 3


@posix_only
def test_a3_17_a_waiver_for_one_commit_covers_that_attempt_only(project):
    project.hook("pre-commit", "exit 1")
    project.save()
    project.run.record["hooksAtStart"]["states"] = {"pre-commit": "passed"}
    project.choose("pre-commit", "commit:T1#1")
    assert project.commit_hooks(attempt="T1#1").waived == ("pre-commit",)
    for attempt in ("T1#2", "T1#11", "T2#1", None):
        result = project.commit_hooks(attempt=attempt)
        assert not result.ok and result.waived == ()


def test_a3_17_only_a_skip_hook_choice_is_a_waiver(project):
    choice = {"kind": "skip-test", "name": "pre-commit", "scope": "run", "answer": "x"}
    project.run.record["choices"] = [choice]
    assert not krun_hooks._waived(project.run, "pre-commit", "T1#1")


def entry_for(**fields) -> dict:
    return {**krun_hooks._entry("pre-commit", "0", "0", "commit", "T1#1"), "why": "it ended with exit code 1", "output": "found it\n", **fields}


@pytest.mark.parametrize(("fields", "attended", "options"), [
    ({}, True, ("stop", "skip pre-commit for this one commit of T1#1")),
    ({}, False, ("stop",)),
    ({"attempt": None}, True, ("stop",)),
    ({"attempt": None, "when": "start"}, True, ("stop", "skip pre-commit for this run")),
    ({"attempt": None, "when": "start"}, False, ("stop",)),
])
def test_l27_the_question_offers_only_what_choice_accepts(project, fields, attended, options):
    project.run.record["attended"] = attended
    question = krun_hooks.skip_question(project.run, entry_for(**fields))
    assert (question.code, question.items, question.options) == ("hook-not-passed", ("pre-commit",), options)
    assert "found it" in question.text and "exit code 1" in question.text and "outside the sandbox" not in question.text
    assert ("skips everything inside it, such as a secret scan" in question.text) == (len(options) == 2)


def test_l27_before_unattended_work_starts_the_operator_can_still_answer(project):
    project.run.record.update(attended=False, tasks={})
    question = krun_hooks.skip_question(project.run, entry_for(when="start", attempt=None, state="not tested", why="no sample", output=""))
    assert question.options[1:] == ("skip pre-commit for this run",) and "was not tested: no sample" in question.text


# --------------------------------------------------------------------------- #
# The test at the start
# --------------------------------------------------------------------------- #


@pytest.fixture
def fresh(project, tmp_path):
    """The throwaway worktree of the hook test."""
    return project.worktree(Path(os.path.realpath(tmp_path)) / "checks" / "1")


@posix_only
def test_l27_every_hook_is_tested_with_a_staged_sample(project, fresh):
    project.hook("pre-commit", "git diff --cached; exit 1")
    project.hook("prepare-commit-msg", 'echo "Ticket: 1" >> "$1"')
    project.hook("commit-msg", 'cat "$1"')
    project.save()
    entries = krun_hooks.test_hooks(project.run, project.plan, fresh)
    assert [(entry["hook"], entry["state"], entry["when"]) for entry in entries] == [
        ("pre-commit", "failed", "start"), ("prepare-commit-msg", "passed", "start"), ("commit-msg", "passed", "start")]
    assert "+# kata hook test" in entries[0]["output"] and "src/a.py" in entries[0]["output"]
    assert "src/b.py" not in entries[0]["output"]  # one file per type
    assert f"Kata-Run: {runkit.RUN_ID}" in entries[2]["output"] and "Ticket" not in entries[2]["output"]
    assert project.run.record["hooksAtStart"]["states"] == {
        "pre-commit": "failed", "prepare-commit-msg": "passed", "commit-msg": "passed"}
    assert [entry["id"] for entry in entries] == [1, 2, 3] and all(entry["noSample"] == [] for entry in entries)
    assert not (project.run.dir / "messages").exists()
    assert kit.plain_git(project.repo, "status", "--porcelain") == ""


@posix_only
def test_l27_after_the_choice_the_hook_is_waived_and_not_run_again(project, fresh, tmp_path):
    project.hook("pre-commit", f'echo x >> "{project.home}/ran"; exit 1')
    project.save()
    project.run.record["tasks"] = {}
    krun_hooks.test_hooks(project.run, project.plan, fresh)
    project.choose("pre-commit")
    (entry,) = krun_hooks.test_hooks(project.run, project.plan, project.worktree(Path(os.path.realpath(tmp_path)) / "checks" / "2"))
    assert entry["state"] == "waived" and project.run.record["hooksAtStart"]["states"] == {"pre-commit": "waived"}
    assert (project.home / "ran").read_text(encoding="utf-8") == "x\n"


@posix_only
def test_l27_without_a_sample_a_hook_is_not_tested(project, fresh):
    project.hook("pre-commit", "exit 0")
    project.hook("commit-msg", "exit 0")
    project.save()
    entries = krun_hooks.test_hooks(project.run, project.give(T1=["web/new.ts"], T2=["docs/"]), fresh)
    assert [(entry["hook"], entry["state"], entry["exit"]) for entry in entries] == [
        ("pre-commit", "not tested", None), ("commit-msg", "passed", 0)]
    assert entries[0]["noSample"] == [".ts", "docs/"] and krun_record.results(project.run)[0]["state"] == "not tested"
    project.run.record["tasks"] = {}
    project.choose("pre-commit")  # the same choice as for a failed one
    entries = krun_hooks.test_hooks(project.run, project.plan, fresh)
    assert entries[0]["state"] == "waived"


@posix_only
def test_l27_a_type_without_a_sample_is_named_beside_a_real_test(project, fresh):
    project.hook("pre-commit", "exit 0")
    project.save()
    (entry,) = krun_hooks.test_hooks(project.run, project.give(T1=["src/a.py"], T2=["web/new.ts"]), fresh)
    assert (entry["state"], entry["noSample"]) == ("passed", [".ts"])


@posix_only
def test_l27_a_sample_that_git_does_not_stage_is_none(project, fresh):
    project.hook("pre-commit", "exit 0")
    project.save()
    kit.plain_git(fresh, "update-index", "--assume-unchanged", "src/a.py")
    (entry,) = krun_hooks.test_hooks(project.run, project.plan, fresh)
    assert (entry["state"], entry["noSample"]) == ("not tested", [".py"])


@posix_only
def test_l27_a_tracked_link_is_no_sample(project, fresh):
    project.hook("pre-commit", "exit 0")
    project.save()
    (fresh / "way.ts").symlink_to("src/a.py")
    kit.plain_git(fresh, "add", "way.ts")
    kit.plain_git(fresh, "commit", "-qm", "link", "--no-verify")
    (entry,) = krun_hooks.test_hooks(project.run, project.give(T1=["way.ts"], T2=["src/b.py"]), fresh)
    assert (entry["state"], entry["noSample"]) == ("passed", [".ts"])


@posix_only
def test_l27_a_hook_that_eats_katas_lines_fails_the_test(project, fresh):
    project.hook("commit-msg", 'echo plain > "$1"')
    project.save()
    (entry,) = krun_hooks.test_hooks(project.run, project.plan, fresh)
    assert (entry["state"], entry["exit"]) == ("failed", 0)


@posix_only
def test_l27_hooks_are_never_tested_in_main_or_beside_staged_work(project, fresh):
    project.hook("pre-commit", "exit 0")
    project.save()
    with pytest.raises(Refusal) as refused:
        krun_hooks.test_hooks(project.run, project.plan, project.repo)
    assert refused.value.code == "hook-test-in-main" and kit.plain_git(project.repo, "status", "--porcelain") == ""
    put(fresh / "other.txt", "x", 0o644)
    kit.plain_git(fresh, "add", "other.txt")
    with pytest.raises(Refusal) as refused:
        krun_hooks.test_hooks(project.run, project.plan, fresh)
    assert refused.value.code == "worktree-not-clean" and refused.value.items == ("other.txt",)
    assert project.confined_calls() == []


def test_l27_no_hooks_means_nothing_to_test(project):
    project.save()
    assert krun_hooks.test_hooks(project.run, project.plan, project.tree) == []
    assert kit.plain_git(project.tree, "status", "--porcelain") == ""


def test_l27_samples_prefer_owned_files_and_cover_folders(project):
    plan = project.give(T1=["src/z.py", "docs/"], T2=["Makefile"])
    tracked = ["a.py", "src/z.py", "docs/x.md", "docs/y.JSON", "Makefile", "c.ts"]
    assert krun_hooks._samples(tracked, plan) == (
        {".py": "src/z.py", ".md": "docs/x.md", ".json": "docs/y.JSON", "makefile": "Makefile"}, [])


@pytest.mark.parametrize(("name", "before", "after"), [
    ("a.py", b"x = 1\n", b"x = 1\n\n\n# kata hook test\n"),
    ("a.sh", b"x", b"x\n# kata hook test\n"),
    ("a.ts", b"x\r\n", b"x\r\n// kata hook test\r\n"),
    ("a.md", b"x\n", b"x\n<!-- kata hook test -->\n"),
    ("a.css", b"", b"/* kata hook test */\n"),
    ("a.json", b"{}\n", b"{}\n\n"),
])
def test_l27_the_small_change_keeps_the_file_valid(name, before, after):
    assert krun_hooks._small_change(name, before) == after


# --------------------------------------------------------------------------- #
# The real program. No model, no account, a temporary CODEX_HOME
# --------------------------------------------------------------------------- #


@pytest.fixture
def real(tmp_path):
    """A project for the real ``codex``, outside every temporary folder, where the sandbox refuses writes."""
    program = shutil.which("codex")
    if program is None:
        pytest.skip("codex program not found")
    ground = Path(os.environ.get("KATA_CODEX_LOCAL_DIR") or Path(__file__).resolve().parents[2] / ".kata").resolve()
    if krun_env.lies_in(ground, krun_env.DEFAULT_DEPS.temp_dirs):
        pytest.skip("this checkout lies in a temporary folder; KATA_CODEX_LOCAL_DIR names another place")
    ground.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="codex-local-", dir=ground))
    home = tmp_path / "codex-home"
    home.mkdir()
    try:
        project = Project(base, files={"scan.sh": "exit 0\n"})
        project.run.deps = krun_env.Deps(environ={**krun_env.operator_environ(), "CODEX_HOME": str(home)})
        yield project
    finally:
        shutil.rmtree(base)  # ``ground`` stays: another test may be using it


@pytest.mark.codex_local
@posix_only
def test_a3_15_real_hook_sees_staged_content_and_its_exit_code_comes_back(real):
    real.hook("pre-commit", "git diff --cached -- '*.py'; exit 3")
    real.save()
    result = real.commit_hooks()
    assert not result.ok and result.failed["exit"] != 0 and "+a = 2" in result.failed["output"]
    assert result.failed["exit"] == 3


@pytest.mark.codex_local
@posix_only
def test_a3_15_real_hook_cannot_write_outside_the_worktree(real):
    places = [real.repo, real.common, real.run.dir / "hooks", real.integration, krun_git._entry(real.repo, real.tree)]
    tries = "\n".join(f'(echo x > "{place}/written") 2>/dev/null && echo "wrote {place}"' for place in places)
    real.hook("pre-commit", f"{tries}\necho x > inside.txt\nexit 0")
    real.save()
    result = real.commit_hooks()
    assert result.ok and "wrote" not in result.hooks[0]["output"]
    assert not any((place / "written").exists() for place in places)
    assert (real.tree / "inside.txt").read_text(encoding="utf-8") == "x\n"


@pytest.mark.codex_local
@posix_only
def test_a3_15_real_message_hooks_edit_their_copy(real):
    real.hook("prepare-commit-msg", 'echo "Ticket: 1" >> "$1"')
    real.hook("commit-msg", 'grep -q "Ticket: 1" "$1"')
    real.save()
    assert real.commit_hooks().ok
    assert real.kept.read_text(encoding="utf-8") == f"{MESSAGE}Ticket: 1\n"


@pytest.mark.codex_local
@posix_only
def test_a3_16_real_husky_hook_from_main_blocks(real):
    put(real.repo / ".husky" / "pre-commit", "sh scan.sh; exit 1\n", 0o644)
    husky(real)
    real.save()
    result = real.commit_hooks()
    assert not result.ok and result.failed["hook"] == "pre-commit" and result.failed["exit"] == 1


@pytest.mark.codex_local
@posix_only
def test_l27_real_hook_test_in_a_worktree_outside_main(real):
    real.hook("pre-commit", "git diff --cached --name-only")
    real.hook("commit-msg", "exit 0")
    real.save()
    entries = krun_hooks.test_hooks(real.run, real.plan, real.worktree(real.repo.parent / "throwaway"))
    assert [entry["state"] for entry in entries] == ["passed", "passed"] and "src/a.py" in entries[0]["output"]
    assert json.loads((real.run.dir / "results" / "1.json").read_text(encoding="utf-8"))["exit"] == 0
    assert real.run.record["sandbox"]["profile"] == krun_sandbox.WRITE
