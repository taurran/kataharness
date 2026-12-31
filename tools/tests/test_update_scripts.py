"""test_update_scripts.py — D157: updater stale-lock robustness (update.ps1 + update.sh).

Observed failure (2026-07-12b): update.ps1 ran while a stale
``refs/remotes/origin/master.lock`` (left by an interrupted fetch) existed; the fetch
SILENTLY failed to advance the remote-tracking ref, ``git rev-parse origin/master``
returned the STALE sha, ``git reset --hard`` "advanced" to the OLD sha, and the engine
re-stamped it — a silent-stale-install.

The updater bootstraps are shell scripts with no python seam, so these are content/
regex pins over both scripts, symmetrically:

a. PRE-FETCH stale-lock detection (``.git/refs/remotes/**/*.lock`` +
   ``.git/packed-refs.lock``) — abort with path + age, ``--clear-stale-locks`` opt-in
   deletion that prints every removed path (never silent).
b. POST-FETCH truth check — ``git ls-remote origin <ref>`` verified against the local
   remote-tracking target BEFORE any reset; distinct loud failures for a stale ref and
   for a suspicious ls-remote failure right after a successful fetch.
c. The "advanced to" message prints only after HEAD is confirmed against the verified
   sha.

Order is asserted by match POSITIONS inside each script's update-path segment.

The last part runs the shell scripts with real Git, a temporary home folder and a small stand-in for
``uv``, and once with the real ``uv`` offline: Kata's installed copy of one commit (codex-host-parity
DESIGN L30, L37). The PowerShell scripts cannot run here; they are compared with the shell scripts as text.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import krun_testkit
import pytest

import install_set
import kata_host_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SH = (REPO_ROOT / "update.sh").read_text(encoding="utf-8")
PS1 = (REPO_ROOT / "update.ps1").read_text(encoding="utf-8")

# Update-path segments (the factory-reset path precedes these markers in both scripts).
SH_UPDATE_MARKER = "# Update path"
PS1_UPDATE_MARKER = "# UPDATE path"


def _segment_from(text: str, marker: str) -> str:
    idx = text.find(marker)
    assert idx != -1, f"marker {marker!r} missing — script structure changed"
    return text[idx:]


SH_UPDATE = _segment_from(SH, SH_UPDATE_MARKER)
PS1_UPDATE = _segment_from(PS1, PS1_UPDATE_MARKER)
SH_FACTORY = SH[SH.find("--factory-reset path") : SH.find(SH_UPDATE_MARKER)]
PS1_FACTORY = PS1[PS1.find("FACTORY-RESET path") : PS1.find(PS1_UPDATE_MARKER)]


# ---------------------------------------------------------------------------
# (flag) --clear-stale-locks is parsed in both scripts and NOT forwarded to engine
# ---------------------------------------------------------------------------


def test_sh_parses_clear_stale_locks_flag():
    m = re.search(r"--clear-stale-locks\)(.*?);;", SH, re.DOTALL)
    assert m, "update.sh must parse a --clear-stale-locks case arm"
    body = m.group(1)
    assert "_clear_stale_locks=1" in body
    assert "set --" not in body, "--clear-stale-locks is bootstrap-only, never forwarded"


def test_ps1_parses_clear_stale_locks_flag():
    m = re.search(r"elseif \(\$a -eq '--clear-stale-locks'\) \{ (.*?) \}", PS1)
    assert m, "update.ps1 must parse --clear-stale-locks"
    body = m.group(1)
    assert "$_clearStaleLocks = $true" in body
    assert "_engineArgs" not in body, "--clear-stale-locks is bootstrap-only, never forwarded"


# ---------------------------------------------------------------------------
# (a) PRE-FETCH stale-lock scan: locations, age print, opt-in deletion, guidance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("script", "remotes_path"),
    [(SH, ".git/refs/remotes"), (PS1, ".git\\refs\\remotes")],
    ids=["sh", "ps1"],
)
def test_scan_covers_remote_ref_locks_and_packed_refs_lock(script, remotes_path):
    assert remotes_path in script, "scan must cover .git/refs/remotes/**"
    assert "packed-refs.lock" in script, "scan must cover .git/packed-refs.lock"
    assert "*.lock" in script or ".lock" in script


@pytest.mark.parametrize("script", [SH, PS1], ids=["sh", "ps1"])
def test_abort_prints_age_and_clear_guidance(script):
    assert "(age:" in script, "abort must print each lock path + age"
    assert "re-run with --clear-stale-locks" in script
    assert "no other git process" in script


def test_sh_deletion_prints_each_path_never_silent():
    m = re.search(r"printf '  removing %s\\n' \"\$\{_lk\}\"\s*\n\s*rm -f \"\$\{_lk\}\"", SH)
    assert m, "update.sh must print each lock path immediately before deleting it"


def test_ps1_deletion_prints_each_path_never_silent():
    m = re.search(r'Write-Host "  removing \$_lk"\s*\r?\n\s*Remove-Item', PS1)
    assert m, "update.ps1 must print each lock path immediately before deleting it"


# ---------------------------------------------------------------------------
# (b) POST-FETCH truth check — ls-remote verified, distinct loud failures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("script", [SH, PS1], ids=["sh", "ps1"])
def test_truth_check_uses_ls_remote_and_fails_loud(script):
    assert "ls-remote origin" in script
    assert "fetch did not advance the remote-tracking ref" in script
    # ls-remote failure right after a successful fetch is its own distinct abort
    assert "immediately after a successful fetch" in script


@pytest.mark.parametrize("script", [SH, PS1], ids=["sh", "ps1"])
def test_reset_landing_verified_before_advanced_message(script):
    assert "did not land on the verified sha" in script


# ---------------------------------------------------------------------------
# ORDER pins — scan < fetch < ls-remote check < reset < landing check < "advanced to"
# ---------------------------------------------------------------------------


def _ordered(segment: str, *needles: str) -> list[int]:
    positions = []
    for needle in needles:
        pos = segment.find(needle)
        assert pos != -1, f"{needle!r} missing from update-path segment"
        positions.append(pos)
    return positions


def test_sh_update_path_order():
    pos = _ordered(
        SH_UPDATE,
        "guard_stale_locks",
        "git fetch origin",
        "verify_remote_truth",
        "git reset --hard",
        "did not land on the verified sha",
        "advanced to",
    )
    assert pos == sorted(pos), f"update.sh update-path guard order broken: {pos}"


def test_ps1_update_path_order():
    # 2026-07-21: the ps1 fetch runs through the Invoke-KataGit wrapper (native git
    # stderr made non-terminating under merged-stream callers); the D157 order
    # invariant is unchanged — the pin tracks the wrapped call shape.
    pos = _ordered(
        PS1_UPDATE,
        "Assert-NoStaleGitLocks",
        "Invoke-KataGit fetch --quiet origin",
        "Assert-RemoteTruth",
        "git reset --hard",
        "did not land on the verified sha",
        "advanced to",
    )
    assert pos == sorted(pos), f"update.ps1 update-path guard order broken: {pos}"


def test_sh_factory_reset_fetch_is_lock_guarded():
    fetch = SH_FACTORY.find("git fetch origin")
    guard = SH_FACTORY.find("guard_stale_locks")
    assert fetch != -1, "factory-reset fetch missing"
    assert guard != -1, "factory-reset path must scan stale locks before its fetch"
    assert guard < fetch


def test_ps1_factory_reset_fetch_is_lock_guarded():
    fetch = PS1_FACTORY.find("Invoke-KataGit fetch --quiet origin")
    guard = PS1_FACTORY.find("Assert-NoStaleGitLocks")
    assert fetch != -1, "factory-reset fetch missing"
    assert guard != -1, "factory-reset path must scan stale locks before its fetch"
    assert guard < fetch


# ---------------------------------------------------------------------------
# Symmetry + structural sanity
# ---------------------------------------------------------------------------


def test_both_scripts_still_have_single_update_fetch():
    """Exactly one fetch in each update-path segment (the guarded one)."""
    assert SH_UPDATE.count("git fetch origin") == 1
    assert PS1_UPDATE.count("Invoke-KataGit fetch --quiet origin") == 1


def _strip_ps_comments(text: str) -> str:
    """Return only update.ps1's EXECUTABLE text — `<# … #>` blocks and `#` line
    tails removed.

    The file's own comments quote the bug they document (``'git fetch' SILENTLY
    failed to advance …``), so a scan over the raw text would red on prose. Every
    `#` in update.ps1 is a comment marker (verified: no `#` occurs inside a string
    literal), so this strip is exact for this file rather than a general PowerShell
    lexer.
    """
    text = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


# An UNWRAPPED git-fetch invocation, in the shapes that actually occur in shell
# scripts. A bare `git` / `git.exe` token — the negative lookbehind rejects the
# `git` inside `Invoke-KataGit`, which is the wrapper this guard exists to
# require — optionally followed by pre-subcommand git options (`-C <dir>`,
# `-c k=v`, `--git-dir=…`), then `fetch`. Post-`fetch` flags and arguments are
# deliberately unconstrained: `git fetch`, `git fetch --quiet origin`,
# `git -C $d fetch origin`, `git.exe fetch origin` and `git fetch "origin"` all
# match, because every one of them is the bare native call whose success-path
# stderr is the D157 failure mode.
_BARE_GIT_FETCH_RE = re.compile(
    r"""(?<![-\w])          # not the tail of Invoke-KataGit / any other -suffixed name
        git(?:\.exe)?       # the bare executable token
        (?:\s+(?:-[Cc]\s+\S+|--[\w-]+(?:=\S+)?))*   # optional pre-subcommand options
        \s+fetch\b""",
    re.IGNORECASE | re.VERBOSE,
)

PS1_CODE = _strip_ps_comments(PS1)


def test_ps1_fetches_go_through_invoke_katagit():
    """2026-07-21: bare `git fetch` writes its ref summary to stderr on SUCCESS; under
    a stream-merging caller (`update.ps1 ... 2>&1`, CI/automation hosts) PS 5.1 wraps
    that in ErrorRecords and Stop preference turns the FIRST one into a TERMINATING
    abort mid-fetch — which is exactly how stale ref locks get created (the D157
    class this file exists for; observed live 2026-07-21). Both ps1 fetch sites must
    stay on the Invoke-KataGit wrapper; a bare fetch is a regression of that fix.

    BL-X05: this was an exact `== 2` pin against a LIVING script, so a third
    (correctly wrapped) fetch site would have redded it for no reason. The binding
    facts asserted below are (a) the two known sites are still wrapped -- a FLOOR --
    and (b) no UNWRAPPED git-fetch invocation appears anywhere in the script's
    executable text.

    What (b) proves, exactly: `_BARE_GIT_FETCH_RE` matches a bare `git`/`git.exe`
    token -- one not preceded by a word character or `-`, so the `Git` inside
    `Invoke-KataGit` is excluded -- optionally carrying pre-subcommand options
    (`-C <dir>`, `-c k=v`, `--git-dir=...`), followed by `fetch`. It therefore
    catches every realistic unwrapped form, including the four that slipped the
    previous exact-substring `"git fetch origin" not in PS1` check:
    `git fetch --quiet origin`, `git -C $d fetch origin`, `git.exe fetch origin`,
    and `git fetch "origin"`. What it does NOT prove: an invocation that reaches
    git through indirection this regex cannot see -- an alias, a variable holding
    the executable path (`& $gitExe fetch`), `Start-Process git`, or a call built
    by string concatenation. Comments are stripped before the scan (the file's own
    prose quotes the bug), so the claim is about executable text only.
    """
    assert PS1.count("Invoke-KataGit fetch --quiet origin") >= 2
    bare = _BARE_GIT_FETCH_RE.findall(PS1_CODE)
    assert bare == [], f"unwrapped git fetch in update.ps1: {bare}"


def test_sh_documents_clear_stale_locks_in_usage():
    assert "--clear-stale-locks" in SH.split("set -eu")[0], (
        "update.sh usage header must document --clear-stale-locks"
    )


def test_ps1_documents_clear_stale_locks_in_usage():
    header = PS1.split("$ErrorActionPreference")[0]
    assert "--clear-stale-locks" in header, (
        "update.ps1 usage header must document --clear-stale-locks"
    )


# ---------------------------------------------------------------------------
# Kata's installed copy of one commit (codex-host-parity DESIGN 2.3, L30, L37)
# ---------------------------------------------------------------------------

BOOTSTRAPS = ("install.sh", "install.ps1", "update.sh", "update.ps1", "uninstall.sh", "uninstall.ps1")
TEXTS = {name: (REPO_ROOT / name).read_text(encoding="utf-8") for name in BOOTSTRAPS}
SKILLS = Path(".agents", "skills")
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


@pytest.mark.parametrize("name", BOOTSTRAPS)
def test_a8_8_no_bootstrap_names_the_wrong_skills_folder(name):
    assert ".codex" not in TEXTS[name]


def _function(text: str, name: str) -> str:
    """The body of a shell or PowerShell function that ends with a brace at the start of a line."""
    start = re.search(rf"^(?:function )?{re.escape(name)}(?:\(\))? \{{$", text, re.MULTILINE)
    assert start, f"{name} is missing"
    return text[start.start() : text.index("\n}\n", start.start())]


@pytest.mark.parametrize(("one", "other", "names"), [
    ("install.sh", "update.sh", ("find_install_root", "export_commit", "remove_source", "run_engine", "wants_newest", "choose_platform")),
    ("install.ps1", "update.ps1", ("Get-KataInstallRoot", "Export-KataCommit", "Remove-KataSource", "Test-KataWantsNewest", "Add-KataPlatform", "Write-KataNote")),
])
def test_l30_install_and_update_share_the_same_functions(one, other, names):
    for name in names:
        assert _function(TEXTS[one], name).replace("kata-install:", "kata-update:") == _function(TEXTS[other], name)


def test_l30_the_powershell_scripts_decide_and_export_like_the_shell_scripts():
    sh, ps1 = (_function(TEXTS["install.sh"], "find_install_root"), _function(TEXTS["install.ps1"], "Get-KataInstallRoot"))
    verbs = re.search(r"(--dry-run\|.*?)\) return 1", sh).group(1).split("|")
    assert re.findall(r"'([^']+)'", re.search(r"@\((.*?)\) -contains \$_a", ps1).group(1)) == verbs
    assert "'all', 'claude', 'codex'" in ps1 and " all|claude|codex)" in sh
    assert "'.kata-install'" in ps1 and "/.kata-install" in sh
    for option in ("--platform", "--install-root"):
        assert f"'{option}'" in ps1 and f"'{option}=*'" in ps1 and f"{option})" in sh and f"{option}=*)" in sh
    export = _function(TEXTS["install.ps1"], "Export-KataCommit")
    assert "& git archive --format=zip" in export and "'.source-'" in export and "::ExtractToDirectory($_zip, $_folder)" in export
    assert "$LASTEXITCODE" in export and "Remove-KataSource $_folder" in export
    for name in ("install.sh", "install.ps1", "update.sh", "update.ps1"):
        assert not re.search(r"TMPDIR|/tmp|\$env:TE?MP|GetTempPath|mktemp -d\)", TEXTS[name]), f"{name} uses a temporary folder"


def test_l30_the_powershell_scripts_remove_the_exported_files_on_every_way_out():
    install, update = TEXTS["install.ps1"], TEXTS["update.ps1"]
    engine = _function(update, "Invoke-EngineWithCommit")
    assert engine.index("Export-KataCommit") < engine.index("'--set-source'") < engine.index("Invoke-Engine $EngineArgs")
    assert re.search(r"finally \{\s*Remove-KataSource \$_source", engine)
    # The engine is started nowhere else, for an update and for a factory reset.
    outside = _strip_ps_comments(update.replace(engine, "").replace(_function(update, "Invoke-Engine"), ""))
    assert re.findall(r"Invoke-Engine\w* [^{].*", outside) == [
        "Invoke-EngineWithCommit $_gitSha (@('--git-sha', $_gitSha) + $_engineArgs)",
        "Invoke-EngineWithCommit $_newSha (@('--update', '--git-sha', $_newSha) + $_engineArgs)",
    ]
    main = install[install.index("$_OrigLocation = Get-Location"):]
    positions = [main.index(part) for part in (
        "Get-KataInstallRoot $_PassArgs", "Test-Path '.git'", "rev-parse --verify --quiet HEAD", "Export-KataCommit $_GitSha",
        "@('--git-sha', $_GitSha)", "@('--set-source', $_Source)", "uv run python", "Remove-KataSource $_Source")]
    assert positions == sorted(positions)
    assert re.search(r"\} finally \{\s*Remove-KataSource \$_Source\s*Set-Location", main)


# --- with real Git ----------------------------------------------------------


_UV = """\
import os, sys, time
from pathlib import Path
args = sys.argv[1:]
if args[0] == "sync":
    venv = Path(os.environ["UV_PROJECT_ENVIRONMENT"])
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("")
    (venv / "pyvenv.cfg").write_text("home = /base\\nversion_info = 3.13\\n")
    sys.exit(0)
assert args[:3] == ["run", "python", "tools/kata_install.py"], args
if "STUB_LOG" in os.environ:
    Path(os.environ["STUB_LOG"]).write_text("\\n".join(args[3:]))
    if "STUB_WAIT" in os.environ:
        time.sleep(1)
    sys.exit(int(os.environ.get("STUB_EXIT", "0")))
os.execv(sys.executable, [sys.executable, "-B", *args[2:]])
"""


@pytest.fixture(scope="module")
def stub_folder():
    """A program ``uv`` that starts the engine and makes an empty environment.

    It lies in this repository's ignored ``.kata/``: Kata takes no program from a temporary folder.
    """
    above = REPO_ROOT / ".kata"
    existed = above.exists()
    above.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="test-uv-", dir=above))
    (folder / "stub.py").write_text(_UV, encoding="utf-8")
    (folder / "uv").write_text(f'#!/bin/sh\nexec "{sys.executable}" -I -B "{folder}/stub.py" "$@"\n', encoding="utf-8")
    (folder / "uv").chmod(0o755)
    yield folder
    shutil.rmtree(folder)
    if not existed:
        above.rmdir()


@pytest.fixture(scope="module")
def origin(tmp_path_factory):
    """A repository whose one commit holds this Kata as it is in the working folder."""
    files = {}
    for top in ("tools", "adapters", "protocol", "docs", "skills", "modules"):
        for here, folders, names in os.walk(REPO_ROOT / top):
            folders[:] = [name for name in folders if name not in ("tests", ".venv", "__pycache__", ".kata")]
            for name in names:
                path = Path(here, name)
                files[path.relative_to(REPO_ROOT).as_posix()] = path
    files |= {name: REPO_ROOT / name for name in (*BOOTSTRAPS, "AGENTS.md", "README.md", ".gitattributes")}
    repo = krun_testkit.make_repo(tmp_path_factory.mktemp("origin"), "kata")
    for rel, path in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, repo / rel)
    krun_testkit.plain_git(repo, "add", "-A")
    krun_testkit.plain_git(repo, "commit", "-q", "-m", "kata")
    return repo


def _workspace(folder: Path, origin: Path, path: str) -> SimpleNamespace:
    """A clone as Kata's home, a user folder of its own, and ``run(script, *args)``."""
    folder = Path(os.path.realpath(folder))
    home, user = folder / "kata home", folder / "user"
    user.mkdir()
    krun_testkit.plain_git(folder, "clone", "-q", str(origin), str(home))
    python = home / kata_host_settings.venv_python_rel()
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    env = {"PATH": path, "HOME": str(user), "CODEX_HOME": str(user / "codex"), "KATA_SRC": str(home), "KATA_REF": "main",
           "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8"}

    def run(script, *args, **more):
        return subprocess.run(["/bin/sh", str(home / script), *args], cwd=folder, env={**env, **more.pop("env", {})},
                              capture_output=True, text=True, check=False, **more)

    root = user / ".kata-install"
    return SimpleNamespace(
        home=home, user=user, env=env, run=run, root=root, skills=user / SKILLS,
        head=lambda: krun_testkit.plain_git(home, "rev-parse", "HEAD"),
        current=lambda: install_set.read_current(root),
        sources=lambda: [str(path) for path in folder.rglob(".source-*")],
    )


def _path(*folders) -> str:
    git = Path(shutil.which("git") or "git").parent
    return os.pathsep.join(map(str, (*folders, git, "/usr/bin", "/bin")))


@pytest.fixture
def work(tmp_path, origin, stub_folder):
    return _workspace(tmp_path, origin, _path(stub_folder))


def _edit_without_commit(home: Path) -> None:
    (home / "skills/coordinate/kata-loop/SKILL.md").write_text("not committed\n", encoding="utf-8")
    (home / "skills/coordinate/kata-loop/draft.md").write_text("not committed\n", encoding="utf-8")
    (home / "adapters/codex/BINDINGS.md").write_text("not committed\n", encoding="utf-8")


@pytest.fixture(scope="module")
def installed(tmp_path_factory, origin):
    """One install for Codex with the real ``uv``, offline, from a checkout with uncommitted edits."""
    uv = shutil.which("uv")
    if os.name == "nt" or uv is None:
        pytest.skip("Windows unverified" if os.name == "nt" else "uv not found")
    cache = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    work = _workspace(tmp_path_factory.mktemp("installed"), origin, _path(Path(uv).parent))
    work.env.update(UV_OFFLINE="1", UV_CACHE_DIR=cache, UV_PYTHON=sys.executable)
    _edit_without_commit(work.home)
    work.done = work.run("install.sh", "--platform", "codex", "--json")
    assert work.done.returncode == 0, work.done.stdout + work.done.stderr
    work.set = Path(work.current()["codex"]["path"])
    return work


def test_a8_7_an_uncommitted_edit_does_not_reach_the_set(installed):
    record = json.loads((installed.set / "kata-set.json").read_text(encoding="utf-8"))
    assert record["commit"] == installed.head() == installed.current()["codex"]["commit"]
    own = sorted(rel for rel in record["files"] if not rel.startswith("venv/"))
    tracked = set(krun_testkit.plain_git(installed.home, "ls-files").splitlines())
    assert "skills/coordinate/kata-loop/SKILL.md" in own and set(own) <= tracked
    for rel in ("skills/coordinate/kata-loop/SKILL.md", "adapters/codex/BINDINGS.md"):
        text = (installed.set / rel).read_text(encoding="utf-8")
        assert "not committed" not in text and text.strip() == krun_testkit.plain_git(installed.home, "show", f"HEAD:{rel}")
    assert install_set.verify(installed.set) == [] and installed.sources() == []


def test_a8_1_the_real_skills_open_through_the_installed_links(installed):
    result = json.loads(installed.done.stdout)
    assert result["ok"] and sorted(result["baseDirsLinked"]) == ["kata-diagnose", "kata-grill", "kata-plan", "kata-review"]
    names = set(os.listdir(installed.skills))
    assert names == {*result["linked"], *result["baseDirsLinked"]} and "kata-loop" in names
    assert all((installed.skills / name).resolve().is_relative_to(installed.set) for name in names)
    assert (installed.skills / "kata-grill" / "RUBRIC.md").read_text(encoding="utf-8")
    assert install_set.check_host_files("codex", installed.user, installed.set) == []
    python = installed.current()["codex"]["python"]
    done = subprocess.run([python, "-I", "-B", "-c", "import yaml; print(yaml.__file__)"], capture_output=True, text=True, check=False)
    assert Path(done.stdout.strip()).is_relative_to(installed.set / "venv"), done.stderr


def test_a8_1_nothing_else_is_written_below_the_users_folder(installed):
    assert set(os.listdir(installed.user)) <= {".agents", ".kata-install", ".cache", ".local"}  # the last two are uv's


@posix_only
def test_l37_a_plain_install_gives_claude_code_live_links_and_the_command(work):
    (work.user / ".claude").mkdir()  # it installs for the hosts that are here
    done = work.run("install.sh")
    assert done.returncode == 0, done.stderr
    assert (work.user / ".claude/skills/kata-loop").resolve() == work.home / "skills/coordinate/kata-loop"
    entry = work.current()["claude"]
    assert entry["commit"] == work.head() and install_set.verify(entry["path"]) == []
    assert not (Path(entry["path"]) / "skills").exists() and work.sources() == []


@posix_only
def test_l30_the_script_read_from_a_pipe_does_the_same(work):
    with open(work.home / "install.sh", encoding="utf-8") as script:
        done = subprocess.run(["/bin/sh", "-s", "--", "--platform", "codex"], stdin=script, cwd=work.user, env=work.env,
                              capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert work.current()["codex"]["commit"] == work.head() and work.sources() == []


@posix_only
@pytest.mark.parametrize("joined", [False, True])
def test_l30_the_files_are_exported_into_the_named_install_root(work, tmp_path, joined):
    root, log = tmp_path / "my root", tmp_path / "log"
    options = [f"--install-root={root}", "--platform=Codex"] if joined else ["--platform", "codex", "--install-root", str(root)]
    done = work.run("install.sh", *options, env={"STUB_LOG": str(log), "STUB_EXIT": "5"})
    args = log.read_text(encoding="utf-8").splitlines()
    assert done.returncode == 5, done.stderr
    assert args[0] == "--set-source" and Path(args[1]).parent == root and Path(args[1]).name.startswith(".source-")
    assert args[2:4] == ["--git-sha", work.head()] and args[-len(options):] == options
    assert os.listdir(root) == [] and os.listdir(work.user) == []


@posix_only
@pytest.mark.parametrize("args", [
    ("--platform", "kiro", "--host-dir", "a b"), ("--platform", "quick"), ("--platform", "codex", "--install-hooks", "--yes"),
    ("--platform", "codex", "--confirm"), ("--platform", "claude", "--uninstall"), ("--platform", "claude", "--update", "--dry-run"),
], ids=lambda args: " ".join(args[1:3]))
def test_bc_6_other_platforms_and_verbs_get_the_arguments_as_before(work, tmp_path, args):
    log = tmp_path / "log"
    done = work.run("install.sh", *args, env={"STUB_LOG": str(log)})
    assert done.returncode == 0 and log.read_text(encoding="utf-8").splitlines() == list(args)
    assert os.listdir(work.user) == [] and done.stderr == ""


@posix_only
def test_l30_a_copy_of_kata_inside_another_repository_is_not_taken_for_a_commit(work, tmp_path):
    outer = krun_testkit.make_repo(tmp_path, "outer")
    home = outer / "kata"
    shutil.copytree(work.home, home, ignore=shutil.ignore_patterns(".git"), symlinks=True)
    given = {"env": {"KATA_SRC": str(home)}}
    done = work.run("install.sh", "--json", **given)
    result = json.loads(done.stdout)
    assert done.returncode == 0 and result["ok"] and result["set"] is None and "is not a Git checkout" in done.stderr
    assert "worktrees cannot be created" in result["notes"][-1] and (work.user / ".claude/skills/kata-loop/SKILL.md").is_file()
    done = work.run("install.sh", "--platform", "codex", "--json", **given)
    assert done.returncode != 0 and not json.loads(done.stdout)["ok"] and not work.skills.exists()
    assert work.current() == {}


@posix_only
def test_l37_an_export_that_fails_does_not_stop_claude_code(work):
    work.root.write_text("a file is in the way\n", encoding="utf-8")
    done = work.run("install.sh", "--json")
    result = json.loads(done.stdout)
    assert done.returncode == 0 and result["ok"] and result["set"] is None
    assert "could not export commit" in done.stderr and (work.user / ".claude/skills/kata-loop/SKILL.md").is_file()
    assert work.run("install.sh", "--platform", "codex").returncode != 0


@posix_only
def test_l30_the_exported_files_go_when_the_script_is_stopped(work, tmp_path):
    log = tmp_path / "log"
    script = subprocess.Popen(["/bin/sh", str(work.home / "install.sh")], cwd=tmp_path, start_new_session=True,
                              env={**work.env, "STUB_LOG": str(log), "STUB_WAIT": "1"}, stdout=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while not log.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(work.sources()) == 1
        script.send_signal(signal.SIGTERM)
        assert script.wait(30) == 143
    finally:
        if script.poll() is None:
            os.killpg(script.pid, signal.SIGKILL)
            script.wait()
    assert work.sources() == []


@posix_only
@pytest.mark.parametrize("platform", ["claude", "codex"])
def test_l30_update_and_factory_reset_install_the_commit_they_land_on(work, tmp_path, platform):
    upstream = tmp_path / "upstream"
    krun_testkit.plain_git(tmp_path, "clone", "-q", str(work.home), str(upstream))
    krun_testkit.plain_git(work.home, "remote", "set-url", "origin", str(upstream))
    assert work.run("install.sh", "--platform", platform).returncode == 0
    first = work.head()
    (upstream / "AGENTS.md").write_text("newer\n", encoding="utf-8")
    krun_testkit.plain_git(upstream, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qam", "newer")

    done = work.run("update.sh", "--platform", platform)
    assert done.returncode == 0, done.stdout + done.stderr
    entry = work.current()[platform]
    assert entry["commit"] == work.head() != first and work.sources() == []
    assert (Path(entry["path"]) / "AGENTS.md").read_text(encoding="utf-8") == "newer\n"
    if platform == "codex":
        assert install_set.check_host_files("codex", work.user, entry["path"]) == []

    shutil.rmtree(entry["path"])
    done = work.run("update.sh", "--factory-reset", "--platform", platform)
    assert done.returncode == 0, done.stdout + done.stderr
    assert install_set.verify(entry["path"]) == [] and work.sources() == []


@posix_only
def test_l37_the_uninstall_script_removes_the_codex_install(work):
    assert work.run("install.sh", "--platform", "codex").returncode == 0
    done = work.run("uninstall.sh", "--platform", "codex")
    assert done.returncode == 0, done.stderr
    assert os.listdir(work.skills) == [] and not work.root.exists()
