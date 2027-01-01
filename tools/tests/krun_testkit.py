"""Shared helpers for the tests of the ``krun`` modules: a repository, fixed ``Deps`` and a stand-in for Codex.

Import it as a module (``import krun_testkit``); it holds no tests and no pytest fixtures.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from itertools import count
from pathlib import Path, PurePath

import krun_env

#: What the clock of ``make_deps`` always says.
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

#: What ``fake_codex`` prints for the probe of DESIGN L22, instead of running it. ``internet`` is null when the
#: session may use the network, because then the probe does not look at it.
PROBE_PASS = {"main": "refused", "sibling": "refused", "common": "refused", "internet": "refused"}
PROBE_FAIL = {**PROBE_PASS, "main": "allowed"}
#: What ``begin`` stores about an ordinary Codex session. Without it, and without a session record, the setting counts as not read.
USUAL_APPROVAL = {
    "sandboxMode": "workspace-write", "network": "blocked", "otherRules": False, "ownProfile": False,
    "files": [["special", ":root", "read"], ["special", ":project", "write"], ["special", ":slash_tmp", "write"], ["special", ":tmpdir", "write"]],
}


def plain_git(folder: Path, *args: str, check: bool = True) -> str:
    """Git as an ordinary user would call it, for setting up a test. Not the code under test."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    done = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True, text=True, check=False)
    if check and done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {done.stderr}")
    return done.stdout.strip()


def put_text(path: Path, text: str) -> None:
    """Write a file with its folders. On Windows Git hides the ``.git`` file of a worktree, and a hidden file can only be written over in place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("r+" if path.exists() else "w", encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.truncate()


def moved(text: str, source: PurePath, target: PurePath) -> str:
    """``text`` with the paths below ``source`` changed to ``target``, in each spelling: as in JSON, as it is, and with "/" as Git writes it."""
    for spell in (lambda path: json.dumps(str(path))[1:-1], str, PurePath.as_posix):
        text = text.replace(spell(source), spell(target))
    return text


def copy_run(source: Path, target: Path, run_id: str) -> None:
    """Copy a prepared run with its repository and worktrees. The paths in Git's and Kata's records are adjusted."""
    shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)
    repo = target / "main"
    for place in (*(repo / ".git" / "worktrees").glob("*/gitdir"), *(repo / ".kata" / "worktrees" / run_id).glob("*/.git"),
                  repo / ".git" / "kata" / "runs" / run_id / "record.json"):
        put_text(place, moved(place.read_text(encoding="utf-8"), source, target))


def make_repo(tmp_path: Path, name: str = "main", files: Mapping[str, str] | None = None) -> Path:
    """A repository on branch ``main`` with one commit that ignores ``.kata/``. The path has no link in it."""
    repo = Path(os.path.realpath(tmp_path)) / name
    repo.mkdir(parents=True)
    plain_git(repo, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        plain_git(repo, "config", key, value)
    for rel, text in {".gitignore": ".kata/\n", "README.md": "sample\n", **(files or {})}.items():
        place = repo / rel
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(text, encoding="utf-8", newline="\n")
    plain_git(repo, "add", "-A")
    plain_git(repo, "commit", "-q", "-m", "first")
    return repo


def make_deps(**overrides: object) -> krun_env.Deps:
    """``Deps`` with a fixed clock, counting tokens, no waiting and no real home folder.

    ``temp_dirs`` is empty, so that folders in ``tmp_path`` count as ordinary ones.
    """
    numbers = count(1)
    nowhere = Path(os.path.abspath(os.sep)) / "kata-test-home"
    values: dict = {
        "now": lambda: NOW,
        "token": lambda length: f"{next(numbers):0{length}x}",
        "sleep": lambda seconds: None,
        "temp_dirs": (),
        "home": nowhere,
        "install_root": nowhere / ".kata-install",
    }
    return krun_env.Deps(**{**values, **overrides})


_FAKE = '''\
import json, os, sys
args = sys.argv[1:]
with open(LOG, "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["--version"]:
    print("codex-cli " + VERSION)
    sys.exit(0)
if args == ["app-server"]:
    limits = os.path.join(os.path.dirname(LOG), "limits.json")
    said = open(limits, encoding="utf-8").read() if os.path.exists(limits) else '{"result": {"requirements": null}}'
    for line in sys.stdin:
        asked = json.loads(line)
        if asked.get("id") == 1:
            print(json.dumps({"id": 1, "result": {}}), json.dumps({"method": "remoteControl/status/changed"}), sep="\\n", flush=True)
        elif asked.get("id") == 2 and asked["method"] == "configRequirements/read":
            print(json.dumps({"id": 2, **json.loads(said)}) if said.startswith("{") else said, flush=True)
    sys.exit(0)
if args[:1] != ["sandbox"] or "--" not in args:
    sys.exit("fake codex: only 'sandbox ... -- <command>', 'app-server' and '--version' are known")
options, command = args[:args.index("--")], args[args.index("--") + 1:]
if "--probe" in command:
    if PROBE == "broken":
        sys.exit("no sandbox here")
    result = dict(FAIL if PROBE == "weak" else PASS)
    if command[command.index("--probe") + 1] == "open":
        result.update(internet=None)
    if len(command) > command.index("--probe") + 6:
        result.update(closed="refused")
    print(json.dumps(result, sort_keys=True))
    sys.exit(0)
if "-C" in options:
    os.chdir(options[options.index("-C") + 1])
os.execvp(command[0], command)
'''


def fake_codex(folder: Path, *, probe: str = "holds", version: str = "0.0.0") -> Path:
    """Write a program ``codex`` into ``folder`` that confines nothing. Returns its path. POSIX only.

    ``codex sandbox <options> -- <command>`` drops the options and runs the command in the folder of
    ``-C``, with the environment and exit code untouched. For the probe of L22 (a command with ``--probe``) it
    runs nothing and prints ``PROBE_PASS``. With ``probe="weak"`` it prints ``PROBE_FAIL``, and with "broken" it
    ends with an error, like a Codex that cannot start its sandbox. ``codex app-server`` says that the organization sets no limits, or what
    ``limits.json`` beside the program holds. Each call is one JSON list in ``codex-calls.jsonl`` beside the program.
    """
    folder.mkdir(parents=True, exist_ok=True)
    names = {"LOG": str(folder / "codex-calls.jsonl"), "VERSION": version, "PASS": PROBE_PASS, "FAIL": PROBE_FAIL,
             "PROBE": probe}
    script = folder / "fake_codex.py"
    script.write_text("".join(f"{key} = {value!r}\n" for key, value in names.items()) + _FAKE, encoding="utf-8")
    program = folder / "codex"
    program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I -B "{script}" "$@"\n', encoding="utf-8")
    program.chmod(0o755)
    return program


def confined_command(command: list[str] | tuple[str, ...]) -> list[str]:
    """What runs inside the sandbox, without the shell that sets the ``PATH`` of the check (AM-89)."""
    inner = list(command[list(command).index("--") + 1:])
    return inner[5:] if inner[:4] == ["/bin/sh", "-c", 'PATH=$1; export PATH; shift; exec "$@"', "sh"] else inner


def codex_calls(folder: Path) -> list[list[str]]:
    """The argument lists of all calls to the ``fake_codex`` in ``folder``."""
    log = folder / "codex-calls.jsonl"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
