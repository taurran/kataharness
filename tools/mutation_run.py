"""mutation_run.py — deterministic, SANDBOXED mutation-proof runner for KataHarness.

Public API
----------
prove_non_vacuous(source_path, asserted_line, test_cmd, *, runner=None, project_root=None) -> dict
    Run the non-vacuity PROVE step for ONE asserted line — against a SANDBOXED COPY
    of the project tree.  The live source file is read once and NEVER written
    (the D1 phantom-corruption fix: the old mutate-live/restore-in-finally design
    exposed concurrent readers to a corrupted window and persisted the mutation on
    a hard kill; grill record `.planning/specs/mutation-sandbox/GRILL-LEDGER.md`).

prove_many(specs, *, runner=None, workers=1, worker_env=None, since=None, repo=None,
           head="HEAD", previous_results=None) -> list[dict]
    Collector: run prove_non_vacuous over a list of spec dicts, return all
    verdict dicts.  Feed the result to gate_emit.emit_gate_artifacts(mutation_records=...).
    Delta gate (optional): parallel workers with per-worker env, solo specs run
    alone after the batch, and ``since=`` carries unchanged planted breaks
    (``delta_select``).  Defaults reproduce the original serial behaviour.

Sandbox contract (grill D1–D5)
------------------------------
- The PROJECT ROOT (first ancestor of the source carrying ``pyproject.toml`` or
  ``.git``; explicit ``project_root=`` overrides; no marker ⇒ raise, D136) is
  copied to a temp tree, excluding ``.git``/``.venv``/``.kata``/``__pycache__``/
  ``.pytest_cache``/``.ruff_cache``/``node_modules`` and Cargo's ``target``.  ``prove_many`` makes one copy for each worker and
  restores it between proofs (``project_copy``).
- ``test_cmd`` is PATH-REDIRECTED: every literal occurrence of the resolved root
  (``str()`` and ``as_posix()`` flavors) is substituted with the sandbox root —
  EXCEPT occurrences continuing into ``.venv`` (the live interpreter reference,
  e.g. ``<root>\\.venv\\Scripts\\python.exe``, is read-only and must survive).
- A RESIDUAL LIVE-ROOT GUARD then scans the redirected command: any remaining
  slash-agnostic occurrence of the root not followed by ``.venv`` — matched
  case-insensitively on Windows (``os.name == "nt"``), where a case-mismatched
  spelling would silently target the LIVE tree — raises instead of running.
- BOTH runs (baseline on the pristine copy, mutated after the copy's source is
  rewritten) execute inside the sandbox with ``cwd`` = the sandbox root, so the
  comparison differs ONLY by the mutation (DETERMINISM-DOCTRINE law 8).
- ``finally`` removes the sandbox.  What a hard kill leaves is removed by the next start.

Environment of a prepared check (codex-host-parity L23, L28; unset ⇒ behaviour unchanged)
------------------------------------------------------------------------------------------
- ``KATA_COPY_ROOT``: the folder that receives the copies, instead of the temp folder.  With it,
  the default runner also moves ``PYTHONPATH`` entries of the project into the copy, because a
  mutated copy would otherwise import the unmutated code.
- ``KATA_PACKAGE_SOURCE``: the checkout whose installed ``node_modules`` the copy links to.

Record of a proof
-----------------
``testWentRed`` and ``nonVacuous`` are the verdict.  The other fields say what was proved: ``file`` (from the top of the
checkout), ``line`` and ``lineNumber``, ``testCmd`` as it was given, ``tests`` when the spec names them, ``commit`` (the
checked-out commit) and ``uncommitted`` (whether anything outside ``.kata`` differed from it), both null when Git cannot
say, and ``mutantParses``, with ``replacedBy`` when another line took the place of the removed one.  A mutant with a syntax error (``mutantParses: false``) is never non-vacuous.  Null means that
Kata has no parser for the language: then only the test's own output shows why it went red.

Command line
------------
``mutation_run.py --specs <json> --out <json>`` runs ``prove_many`` over a JSON list of specs and
writes the list of records.  Exit 0: every test bites; 1: at least one proves nothing; 2: not run;
3: not run, because the drive has too little room for a copy.

Security note
-------------
source_path / project_root are operator-supplied.  A ``..``-guard (CWE-23) is
applied at the boundary — mirrors the pattern in gate_emit._safe_path.  test_cmd
runs at the same trust level as the existing gate (operator/orchestrator).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# ---------------------------------------------------------------------------
# Path-traversal guard (CWE-23) — mirrors gate_emit._safe_path
# ---------------------------------------------------------------------------

def _safe_source_path(raw: str) -> Path:
    """Reject any path containing a ``..`` segment, then resolve.

    Blocks the traversal-escape primitive so a crafted argument cannot climb
    out of the intended tree.  Sanitises the tainted input at the boundary
    before any filesystem sink.

    Raises:
        ValueError: if ``raw`` contains a ``..`` segment.
    """
    p = Path(raw)
    if any(part == ".." for part in p.parts):
        raise ValueError(
            f"mutation_run: refusing source_path with '..' traversal: {raw!r}"
        )
    return p.resolve()


# ---------------------------------------------------------------------------
# Sandbox plumbing (grill D1/D4/D5)
# ---------------------------------------------------------------------------

def _find_project_root(source: Path) -> Path:
    """First ancestor of *source* carrying ``pyproject.toml`` or ``.git`` (grill D1).

    Fail-closed (D136): no marker anywhere up the tree ⇒ raise — the copy scope is
    never guessed.  Callers with markerless trees pass ``project_root=`` explicitly.
    """
    for candidate in source.parents:
        if (candidate / "pyproject.toml").exists() or (candidate / ".git").exists():
            return candidate
    raise ValueError(
        f"mutation_run: no project root found above {source} (looked for "
        "pyproject.toml/.git in every ancestor). Pass project_root= explicitly."
    )


def _root_pattern(project_root: Path, *, ignorecase: bool) -> re.Pattern:
    """A slash-agnostic regex matching the literal *project_root*, excluding
    occurrences that continue into ``.venv`` (grill D4/D5; adval folds F1/F2).

    Two boundary guards (adval-caught):
    - a RIGHT boundary ``(?![A-Za-z0-9._~-])`` so a root that is a PREFIX of a
      sibling path (``C:\\proj`` vs ``C:\\proj2``, ``<root>-backup``) is never
      rewritten and never trips the residual guard;
    - the ``.venv`` preservation matches only a TRUE ``.venv`` component
      (``[\\/]+\\.venv`` followed by a non-name char) — ``<root>\\.venv-old`` is
      substituted like any other subpath (loud sandbox miss, never a silent
      live reference), and a doubled separator before ``.venv`` still preserves.

    Guard limits (stated, not solved): alternate SPELLINGS of the root — 8.3
    short names (``C:\\DEVPRO~1``), symlinked roots, UNC/admin-share forms — are
    invisible to a literal pattern.  Accepted at the test_cmd trust level:
    commands are machine-built from ``Path.resolve()``/``sys.executable``.
    """
    parts = project_root.parts  # ('C:\\', 'Dev', ...) — first part carries the sep
    escaped = [re.escape(parts[0].rstrip("\\/"))] + [re.escape(p) for p in parts[1:]]
    pattern = (
        r"[\\/]+".join(escaped)
        + r"(?![A-Za-z0-9._~-])"                      # F1: right boundary
        + r"(?![\\/]+\.venv(?![A-Za-z0-9._-]))"        # F2: true .venv component only
    )
    return re.compile(pattern, re.IGNORECASE if ignorecase else 0)


def _redirect_cmd(test_cmd: str, project_root: Path, sandbox_root: Path) -> str:
    """Substitute live-root references in *test_cmd* with the sandbox root (grill D4),
    then apply the residual live-root guard (grill D5).

    Pure function of its inputs on a given platform.  Substitution is exact-case
    and slash-agnostic; the residual scan is case-insensitive on Windows (where a
    case-mismatched spelling would silently target the LIVE tree) and exact-case
    on POSIX (where a case-different path is a genuinely different path).
    """
    substitute = _root_pattern(project_root, ignorecase=False)
    redirected = substitute.sub(lambda _m: str(sandbox_root), test_cmd)
    residual = _root_pattern(project_root, ignorecase=(os.name == "nt"))
    # The scan leaves the substituted places out: a copy that lies inside the project
    # (KATA_COPY_ROOT) has the root in its own path.
    leftover = residual.search(substitute.sub("\0", test_cmd))
    if leftover:
        raise ValueError(
            "mutation_run: test_cmd still references the LIVE project root after "
            f"redirection ({leftover.group(0)!r}) — a mutation gate must never run "
            "against the live tree (D1/D136). Fix the command's root spelling."
        )
    return redirected


def _never_copied() -> set[str]:
    """Names of the folders that no copy gets (grill D1)."""
    import project_copy  # noqa: PLC0415 - sibling tool

    return set(project_copy.EXCLUDES)


def _copy_parent(project_root: Path) -> str | None:
    """The folder for the copy from ``KATA_COPY_ROOT``, made if needed; None = the temp folder."""
    named = os.environ.get("KATA_COPY_ROOT")
    if not named:
        return None
    parent = _safe_source_path(named)
    if parent.is_relative_to(project_root) and not set(parent.relative_to(project_root).parts) & _never_copied():
        raise ValueError(
            f"mutation_run: KATA_COPY_ROOT {parent} lies in a part of the project that is copied, "
            "so the copy would contain itself. Use a folder below .kata or outside the project."
        )
    parent.mkdir(parents=True, exist_ok=True)
    return str(parent)


# ---------------------------------------------------------------------------
# Default subprocess runner (injectable so tests are pure)
# ---------------------------------------------------------------------------

def _sanitized_gate_env() -> dict:
    """Return an env for gate/score subprocesses with nondeterminism stripped (DET-09).

    A gate's exit code feeds a scored/gated result, so the run must be reproducible
    across hosts (DETERMINISM-DOCTRINE law 8). ``PYTEST_ADDOPTS`` (e.g. ``-x --ff``)
    and pytest plugin autoload (e.g. pytest-randomly) can flip a boolean that reaches
    Axis-Q. We strip ``PYTEST_ADDOPTS`` and disable plugin autoload; PATH/uv/git env
    is preserved. Autoload-disable (env) beats ``-p no:randomly`` (argv) because the
    gate command is arbitrary — it may not be pytest at all, where an injected argv
    flag would break it; a target that needs an autoloaded plugin opts back in via
    ``-p <plugin>`` / config (which still loads under autoload-disable).
    ``PYTHONDONTWRITEBYTECODE`` is set, because Python takes a mutant that has the size and the second of the
    file before it for that file, and would run the old compiled code (bounded-disk B4).
    """
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


#: Env keys a per-worker override may never set — they are stripped/pinned by
#: ``_sanitized_gate_env`` for determinism (DET-09), and an override must not undo that.
_PINNED_ENV_KEYS: frozenset[str] = frozenset({"PYTEST_ADDOPTS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"})


_CMD_EXE_CD = re.compile(r"\bcd\s+/d\s+", re.IGNORECASE)
_CHECK_PYTHON = re.compile(r"\$(?:KATA_CHECK_PYTHON\b|\{KATA_CHECK_PYTHON\})")


def _portable_cmd(cmd: str, *, posix: bool | None = None) -> str:
    """Make a ``test_cmd`` written for cmd.exe run under a POSIX shell.

    The ``test_cmd`` convention is ``cd /d "<dir>" && <runner> pytest ...``; ``/d`` (change drive too)
    exists only in cmd.exe. Under ``/bin/sh`` it makes ``cd`` fail, so the baseline run "fails" and
    every mutation proof reads as vacuous. On POSIX (``os.name != "nt"``, or ``posix=True``) the
    ``/d`` flag is dropped. On Windows ``$KATA_CHECK_PYTHON``, which the skills write, becomes
    ``%KATA_CHECK_PYTHON%``, and the rest stays (AM-94).
    """
    if posix is None:
        posix = os.name != "nt"
    return _CMD_EXE_CD.sub("cd ", cmd) if posix else _CHECK_PYTHON.sub("%KATA_CHECK_PYTHON%", cmd)


def _reroot_path(value: str, project_root: Path, sandbox_root: Path) -> str:
    """*value* (a ``PYTHONPATH``) with the entries that lie in the project led to the same folder of the copy.

    An entry in a folder that is never copied (``.venv``, or the copy itself below ``.kata``) stays, as do
    relative and empty entries, which the runner's ``cwd`` already leads into the copy.
    """
    moved = []
    for entry in value.split(os.pathsep):
        if os.path.isabs(entry):
            # resolved first: the mutated file is the resolved one (prove_non_vacuous)
            for spelling in (Path(os.path.realpath(entry)), Path(os.path.normpath(entry))):
                if spelling.is_relative_to(project_root):
                    rel = spelling.relative_to(project_root)
                    if not set(rel.parts) & _never_copied():
                        entry = str(sandbox_root / rel)
                    break
        moved.append(entry)
    return os.pathsep.join(moved)


def _default_runner(
    cmd: str,
    cwd: str | None = None,
    *,
    timeout: float = 600.0,
    env: dict[str, str] | None = None,
    reroot: tuple[Path, Path] | None = None,
    timed_out: list[str] | None = None,
) -> bool:
    """Run *cmd* in a shell (sanitized env, *cwd*) and return True if it exits 0.

    ``cwd`` is the sandbox root during a prove run (grill D2) — relative test
    commands thereby execute inside the sandbox.  Deterministic gate execution
    (DET-09): the command runs under a **sanitized env** — ``PYTEST_ADDOPTS``
    stripped, plugin autoload disabled — which is the determinism win that matters
    (those flip the Axis-Q boolean across hosts).  ``shell=True`` is deliberately
    RETAINED: the ``test_cmd`` contract is a shell string using shell
    metacharacters (``cd /d "<dir>" && <py> -m pytest ...``), so argv-tokenizing
    it would break every caller; the sink runs at operator/orchestrator trust and
    is registered in ``protocol/exec-safety.md``.  A hung command is bounded by
    *timeout* (seconds, default 600); on ``subprocess.TimeoutExpired`` the runner
    returns **False** — a timeout is a FAILURE-shaped verdict, never a hang and
    never an exception surfacing as success (D136: no silent-permissive default;
    the gate goes red).  *env* holds per-worker overrides (e.g. a distinct
    ``CARGO_TARGET_DIR`` per parallel worker) merged over the sanitized env.
    *reroot* ``(project root, copy)`` leads ``PYTHONPATH`` into the copy (:func:`_reroot_path`).
    *timed_out* gets a command that was stopped: its own programs may go on, so its copy is not used again.
    """
    run_env = _sanitized_gate_env()
    if env:
        run_env.update(env)
    if reroot is not None and run_env.get("PYTHONPATH"):
        run_env["PYTHONPATH"] = _reroot_path(run_env["PYTHONPATH"], *reroot)
    try:
        result = subprocess.run(
            _portable_cmd(cmd), shell=True, capture_output=True, timeout=timeout,
            env=run_env, cwd=cwd,
        )
    except subprocess.TimeoutExpired:
        if timed_out is not None:
            timed_out.append(cmd)
        print(f"[kata] gate runner timeout after {timeout}s: {cmd!r}", file=sys.stderr)
        return False
    return result.returncode == 0


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------

def prove_non_vacuous(
    source_path: str,
    asserted_line: str,
    test_cmd: str,
    *,
    runner: Callable[..., bool] | None = None,
    project_root: str | None = None,
    env: dict[str, str] | None = None,
    say_baseline: bool = False,
    _copies: tuple | None = None,
) -> dict:
    """Run the deterministic, SANDBOXED non-vacuity PROVE step for one asserted line.

    Algorithm (grill D1–D5)
    -----------------------
    1. Guard ``source_path`` (and ``project_root`` when given) against ``..``
       traversal (CWE-23); derive the project root from markers otherwise
       (``pyproject.toml``/``.git``; none ⇒ raise, D136).
    2. Read the original file bytes from the LIVE tree — its ONLY access; the
       live file is never written.
    3. Copy the project root into a temp sandbox (excludes: ``.git``,
       ``.venv``, ``.kata``, ``__pycache__``, ``.pytest_cache``, ``.ruff_cache``,
       ``node_modules`` and Cargo's ``target``), or restore the copy that
       ``prove_many`` made for this worker, and PATH-REDIRECT ``test_cmd`` into it (live-root
       substitution with a ``.venv`` lookahead + the residual live-root guard).
    4. Run the redirected command in the pristine sandbox → ``baseline_passed``.
    5. Apply ``mutation_check.plant`` (the line removed, or ``pass`` / ``if False:`` in
       its place where a Python file would not parse without it) and write the mutated
       text to the SANDBOX copy of the source; run again → ``mutated_passed``.
    6. In a ``finally`` block: remove the sandbox, or hand it back to ``prove_many``. The
       next start removes what a hard kill left (``project_copy.clear_dead``).
    7. Return ``mutation_check.mutation_verdict(...)`` with the facts of the proof.

    Args:
        source_path:   Path to the source file to mutate.  Must not contain ``..``
                       and must live under the project root.
        asserted_line: The exact content of the line to remove for the mutation
                       (no trailing newline needed).  Passed to
                       ``mutation_check.plant``; a missing line raises
                       ``ValueError`` — surfaced to the caller (the live file was
                       never touched).
        test_cmd:      Shell command to run (identical to the gate's ``command``).
                       Absolute references to the project root are redirected into
                       the sandbox; relative commands run with the sandbox root as
                       ``cwd``.
        runner:        Injectable ``(cmd: str, cwd: str) -> bool`` — True means
                       tests passed.  Defaults to a real ``subprocess.run`` wrapper.
                       Inject a callable in tests to stay pure (no real pytest).
        project_root:  Optional explicit tree root to sandbox (``..``-guarded).
                       Defaults to marker derivation from ``source_path``.
        env:           Optional env overrides for both runs (e.g. a per-worker
                       ``CARGO_TARGET_DIR``).  Each value is PATH-REDIRECTED like
                       ``test_cmd`` (a value under the live root lands in the
                       sandbox; a residual live-root reference raises), and the
                       determinism-pinned keys (``PYTEST_ADDOPTS``,
                       ``PYTEST_DISABLE_PLUGIN_AUTOLOAD``) are refused.  When
                       given, the runner is called as ``runner(cmd, cwd, env=...)``;
                       when omitted the call is unchanged (``runner(cmd, cwd)``).

    Returns:
        ``{testWentRed: bool, nonVacuous: bool, ...}`` — the verdict dict from
        ``mutation_check.mutation_verdict`` and the facts named at the top of this file.

    Raises:
        ValueError:  if ``source_path``/``project_root`` contains a ``..`` segment,
                     no project-root marker is found, the source is not under the
                     project root, the redirected command still references the
                     live root (grill D5), or ``asserted_line`` is not found.
        Any exception the runner raises is propagated; the sandbox is still removed.
    """
    # Lazy import so importing mutation_run never hard-fails if mutation_check
    # is missing (e.g. during isolated unit-test collection).
    import mutation_check  # noqa: PLC0415

    default_runner = runner is None
    if runner is None:
        runner = _default_runner
    # case-insensitive: Windows env names are, so `pytest_addopts` would undo the pin there
    pinned = sorted(k for k in (env or {}) if k.upper() in _PINNED_ENV_KEYS)
    if pinned:
        raise ValueError(
            f"mutation_run: env override may not set {pinned} — pinned for determinism (DET-09)"
        )

    path = _safe_source_path(source_path)
    root = _safe_source_path(project_root) if project_root is not None else _find_project_root(path)
    try:
        rel_source = path.relative_to(root)
    except ValueError:
        raise ValueError(
            f"mutation_run: source {path} is not under the project root {root} — "
            "the sandbox copy could not contain it (D136). STOP."
        ) from None

    # 2. Read original bytes — the live tree's ONLY access (never written).
    original = path.read_bytes()
    original_text = original.decode("utf-8")

    # Compute the mutated text BEFORE paying for the sandbox copy
    # (raises ValueError if the line is not found — nothing was copied or run).
    mutated_text, planted = mutation_check.plant(original_text, asserted_line, path.suffix)
    facts = {**_place(path, root), "line": asserted_line, **planted, "testCmd": test_cmd}

    # 3. Sandbox + redirect (grill D1/D4/D5).
    copies, slot = _copies or (_new_copies(root), 0)
    timed_out: list[str] = []
    while True:
        copy, whole = copies.take(slot, root), False
        try:
            sandbox_root = copy.root
            sandbox_source = sandbox_root / rel_source
            if copy.links and not sandbox_source.resolve().is_relative_to(copy.holder.resolve()):
                raise ValueError(
                    f"mutation_run: {path} belongs to an installed package, which the copy only links to — "
                    "writing there would change the installed files. STOP."
                )
            if sandbox_source.read_bytes() != original:
                raise ValueError(f"mutation_run: {path} was changed while proofs were running. Run them again. STOP.")
            run = runner
            if default_runner:
                run = functools.partial(run, timed_out=timed_out)
                if os.environ.get("KATA_COPY_ROOT"):
                    run = functools.partial(run, reroot=(root, sandbox_root))
            redirected_cmd = _redirect_cmd(test_cmd, root, sandbox_root)
            sandbox_cwd = str(sandbox_root)
            extra: dict = {}
            if env is not None:
                extra["env"] = {k: _redirect_cmd(v, root, sandbox_root) for k, v in env.items()}

            # 4. Baseline on the PRISTINE sandbox copy (grill D3).
            baseline_passed: bool = run(redirected_cmd, sandbox_cwd, **extra)
            if not baseline_passed:
                copy.require_room()
                if copy.used and not timed_out:
                    continue  # an earlier proof may have left something that spoils this one, so it gets a new copy

            # 5. Mutate the SANDBOX copy and re-run.
            sandbox_source.write_bytes(mutated_text.encode("utf-8"))
            mutated_passed: bool = run(redirected_cmd, sandbox_cwd, **extra)
            if not mutated_passed:
                copy.require_room()
            whole = not timed_out
            break
        finally:
            # 6. Hand the sandbox back, or remove it; the live tree needs no restore.
            if whole and _copies is not None:
                copies.give(slot, copy)
            else:
                copy.remove()

    # 7. Return verdict
    verdict = {**mutation_check.mutation_verdict(baseline_passed, mutated_passed, planted["mutantParses"]), **facts}
    # Only on request.
    return {**verdict, "baselinePassed": False} if say_baseline and not baseline_passed else verdict


def _new_copies(root: Path):
    """Where the copies of these proofs go. Copies that a dead process left there are deleted first."""
    import project_copy  # noqa: PLC0415 - sibling tool

    parent = _copy_parent(root)
    project_copy.clear_dead(parent)
    return project_copy.Copies(parent, os.environ.get("KATA_PACKAGE_SOURCE"))


def _place(path: Path, root: Path) -> dict:
    """``file``, ``commit`` and ``uncommitted`` of a source file. They only describe the proof, so no Git is no error."""
    import delta_select  # noqa: PLC0415 — sibling tool, holds the one registered Git call

    try:
        top = Path(delta_select._git(str(root), ["rev-parse", "--show-toplevel"]).strip()).resolve()
        commit = delta_select._resolve(str(top), "HEAD")
        changed = delta_select._changed_files(str(top), commit, commit, worktree=True)
        file = path.relative_to(top).as_posix()
        known = delta_select._git(str(top), ["ls-files", "-z", "--", f":(literal){file}"])
        return {"file": file, "commit": commit, "uncommitted": not known or any(not _is_kata(top, name) for name in changed)}
    except (delta_select.SelectionError, ValueError):
        return {"file": path.relative_to(root).as_posix(), "commit": None, "uncommitted": None}


def _is_kata(top: Path, name: str) -> bool:
    """A file of Kata in a checkout: its folder, its graph of the code, and its links to installed packages."""
    return name.split("/", 1)[0] == ".kata" or name == "kata.graph.json" or (
        name.rsplit("/", 1)[-1] == "node_modules" and ((top / name).is_symlink() or (top / name).is_junction()))


def mutation_spec_id(spec: dict, repo_root: Path) -> str:
    """Content id of one planted break: digest of its source, asserted line, test_cmd, project root and inputs.

    Editing any of them yields a NEW id, so a changed entry is never mistaken
    for the one that passed before (delta gate: a new entry always re-runs).

    Raises:
        ValueError: if the source is not under *repo_root* (its diff could not be read).
    """
    src = _safe_source_path(spec["source_path"])
    try:
        rel = src.relative_to(repo_root).as_posix()
    except ValueError:
        raise ValueError(
            f"mutation_run: source {src} is not under repo {repo_root} — its changes "
            "cannot be read, so it can never be carried (D136)."
        ) from None
    root = spec.get("project_root")
    canon = json.dumps(
        {"source": rel, "line": spec["asserted_line"], "cmd": spec["test_cmd"],
         "root": None if root is None else str(root), "inputs": sorted(spec.get("inputs", []))},
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


#: What a record says about its proof. A carried record keeps them, so ``commit`` is the one that it was made at.
_FACTS = ("file", "line", "lineNumber", "testCmd", "tests", "commit", "uncommitted", "mutantParses", "replacedBy")


def _delta_plan(
    specs: list[dict], since: str, repo: str, head: str, previous_results: dict | None,
    global_inputs: Sequence[str] = (),
) -> tuple[list[str], dict[int, dict]]:
    """Ids for every spec, and the carried record for each spec that need not re-run."""
    import delta_select  # noqa: PLC0415 — sibling tool, imported only on the delta path

    repo_root = _safe_source_path(repo)
    ids = [mutation_spec_id(s, repo_root) for s in specs]
    previous = previous_results or {}
    checks = [
        {
            "id": cid,
            "targets": [_safe_source_path(s["source_path"]).relative_to(repo_root).as_posix()],
            "inputs": list(s.get("inputs", [])),
            "solo": bool(s.get("solo", False)),
        }
        for cid, s in zip(ids, specs)
    ]
    usable = [k for k, v in previous.items() if isinstance(v, dict) and isinstance(v.get("nonVacuous"), bool)
              and isinstance(v.get("testWentRed"), bool) and "mutantParses" in v]  # without it nobody looked for a syntax error (AM-110)
    # Re-runs execute on the files on disk, so a carry is only comparable when head IS the
    # checked-out commit; any other head (or an unresolvable one) carries nothing.
    try:
        if delta_select._resolve(str(repo_root), head) != delta_select._resolve(str(repo_root), "HEAD"):
            return ids, {}
    except delta_select.SelectionError:
        return ids, {}
    selection = delta_select.select(str(repo_root), since, head, checks, previous_ids=usable,
                                    global_inputs=global_inputs)
    evidence = {c["id"]: c["evidence"] for c in selection["carry"]}
    carried: dict[int, dict] = {}
    for i, cid in enumerate(ids):
        # A break with no declared inputs (its tests, helpers) can't show that its verdict still
        # holds — a weakened test would let the mutant survive — so it always re-runs.
        if cid in evidence and specs[i].get("inputs"):
            prior = previous[cid]
            carried[i] = {**{key: prior[key] for key in _FACTS if key in prior},
                          "testWentRed": prior["testWentRed"], "nonVacuous": prior["nonVacuous"],
                          "id": cid, "carried": evidence[cid]}
    return ids, carried


def prove_many(
    specs: list[dict],
    *,
    runner: Callable[..., bool] | None = None,
    workers: int = 1,
    worker_env: list[dict[str, str]] | None = None,
    since: str | None = None,
    repo: str | None = None,
    head: str = "HEAD",
    previous_results: dict[str, dict] | None = None,
    global_inputs: Sequence[str] = (),
    say_baseline: bool = False,
) -> list[dict]:
    """Run prove_non_vacuous over a list of spec dicts and collect verdicts.

    Each spec dict must contain:
        ``source_path``   — path to the source file
        ``asserted_line`` — the line to remove for mutation
        ``test_cmd``      — the shell command to run
    and may contain:
        ``project_root``  — explicit tree root to sandbox (else marker-derived)
        ``tests``         — the ids of the tests that prove it; they are repeated in the record
        ``inputs``        — extra repo-relative paths/globs the verdict depends on
                            (the test files the command runs, shared helpers); ``since``
                            mode only, and REQUIRED there: a spec without them always re-runs
        ``solo``          — True for a load-sensitive check (live loopback / timing):
                            run after the parallel batch, alone

    Returns a list of verdict dicts (one per spec, in spec order), suitable for
    passing to ``gate_emit.emit_gate_artifacts(mutation_records=...)``.

    Delta gate (all optional; with none of them the behaviour is the original
    serial loop and the records are those of ``prove_non_vacuous``):

    - ``workers`` > 1 runs independent specs in a thread pool.  Every worker keeps
      one sandbox, which is restored between its proofs, so the live tree is still never written.
    - ``worker_env`` (one dict per worker) gives each concurrently-running
      worker its own env overrides, e.g. a distinct ``CARGO_TARGET_DIR``; no two
      in-flight runs ever hold the same slot.
    - ``since`` (+ ``repo``, ``head``, ``previous_results``) carries the
      previous verdict of every planted break whose target file and ``inputs``
      are unchanged since ``since`` (via ``delta_select``).  Every record then
      carries ``id`` (``mutation_spec_id``); carried ones add ``carried`` = the
      diff evidence.  A new or edited entry, a changed file, or any selection
      failure (unknown base, git error) re-runs — fail-closed.

    Args:
        specs:            spec dicts (above).
        runner:           Optional injectable runner (same semantics as prove_non_vacuous).
        workers:          parallel workers (>= 1; default 1 = serial).
        worker_env:       per-worker env overrides; length must equal ``workers``.
        since:            commit of the last full mutation pass.
        repo:             git repository holding the sources (required with ``since``).
        head:             commit being gated (default ``HEAD``).
        previous_results: ``{id: record}`` from the last full pass.
        global_inputs:    paths/globs (lockfiles, toolchain and test config) whose change
                          re-runs every break.
        say_baseline:     add ``baselinePassed: false`` to the record of a test that
                          failed before the line was removed.

    Returns:
        List of verdict dicts.

    Raises:
        ValueError: bad ``workers``/``worker_env``, ``since`` without ``repo``,
            a source outside ``repo``, plus anything prove_non_vacuous raises
            (the first failure in spec order is re-raised).
    """
    if not isinstance(workers, int) or workers < 1:
        raise ValueError(f"mutation_run: workers must be an int >= 1, got {workers!r}")
    if worker_env is not None and len(worker_env) != workers:
        raise ValueError(
            f"mutation_run: worker_env has {len(worker_env)} entries for {workers} workers"
        )
    if since is not None and repo is None:
        raise ValueError("mutation_run: since= requires repo= (the git repository to diff)")

    ids: list[str] | None = None
    results: dict[int, dict] = {}
    if since is not None:
        ids, results = _delta_plan(specs, since, repo, head, previous_results, global_inputs)

    todo = [i for i in range(len(specs)) if i not in results]
    batch = [i for i in todo if not specs[i].get("solo")]
    solo = [i for i in todo if specs[i].get("solo")]
    # last in, first out: a short list makes no more copies than it needs
    slots: queue.LifoQueue[int] = queue.LifoQueue()
    for s in reversed(range(workers)):
        slots.put(s)
    copies: list = []
    making = threading.Lock()

    def the_copies(spec: dict):
        """Made for the first proof, because only that one has a checked project root."""
        with making:
            if not copies:
                path = _safe_source_path(spec["source_path"])
                named = spec.get("project_root")
                copies.append(_new_copies(_safe_source_path(named) if named is not None else _find_project_root(path)))
            return copies[0]

    def run_one(i: int) -> dict:
        spec = specs[i]
        slot = slots.get()
        try:
            verdict = prove_non_vacuous(
                spec["source_path"],
                spec["asserted_line"],
                spec["test_cmd"],
                runner=runner,
                project_root=spec.get("project_root"),
                env=worker_env[slot] if worker_env is not None else None,
                say_baseline=say_baseline,
                _copies=(the_copies(spec), slot),
            )
        finally:
            slots.put(slot)
        if "tests" in spec:
            verdict = {**verdict, "tests": spec["tests"]}
        if ids is not None:
            verdict = {**verdict, "id": ids[i]}
        return verdict

    try:
        if workers == 1 or len(batch) <= 1:
            for i in batch:
                results[i] = run_one(i)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {i: pool.submit(run_one, i) for i in batch}
                try:
                    for i in batch:
                        results[i] = futures[i].result()
                except BaseException:
                    for f in futures.values():
                        f.cancel()
                    raise
        for i in solo:  # load-sensitive: alone, after the batch
            results[i] = run_one(i)
    finally:
        for made in copies:
            made.close()
    return [results[i] for i in range(len(specs))]


# ---------------------------------------------------------------------------
# Command line (codex-host-parity L21, reading 7): proofs inside a prepared check
# ---------------------------------------------------------------------------

def _read_specs(path: Path) -> list[dict]:
    specs = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(specs, list):
        raise ValueError("the specs file must hold a list")
    for number, spec in enumerate(specs, 1):
        for key in ("source_path", "asserted_line", "test_cmd"):
            if not isinstance(spec, dict) or not isinstance(spec.get(key), str):
                raise ValueError(f"entry {number} of the specs file has no text for {key!r}")
    return specs


def main(argv: list[str] | None = None) -> int:
    """Prove the specs of ``--specs`` and write their records, in the same order, to ``--out``."""
    import disk_space  # noqa: PLC0415 — sibling tool
    from fs_atomic import atomic_write_text  # noqa: PLC0415 — only the command writes a file

    parser = argparse.ArgumentParser(description="Run mutation proofs against copies of the project.")
    parser.add_argument("--specs", type=Path, required=True, help="JSON list of specs, as prove_many takes them")
    parser.add_argument("--out", type=Path, required=True, help="JSON list of records to write")
    args = parser.parse_args(argv)
    try:
        if args.out.resolve() == args.specs.resolve():
            raise ValueError("--out must not name the specs file")
        args.out.unlink(missing_ok=True)  # an error must not leave older records behind
        records = prove_many(_read_specs(args.specs), say_baseline=True)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(args.out, json.dumps(records, indent=2, sort_keys=True) + "\n")
    except (OSError, ValueError, disk_space.NoRoom) as exc:
        print(f"mutation_run: no proof was recorded: {exc}", file=sys.stderr)
        return disk_space.EXIT if isinstance(exc, disk_space.NoRoom) else 2
    empty = sum(not record["nonVacuous"] for record in records)
    print(f"mutation_run: {empty} of {len(records)} proofs show nothing" if empty
          else f"mutation_run: all {len(records)} proofs hold")
    return 1 if empty else 0


if __name__ == "__main__":
    # An isolated start (python -I) leaves this folder off the import path.
    _here = str(Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)
    sys.exit(main())
