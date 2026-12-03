"""delta_select.py — delta-gate check selection for KataHarness.

A gate re-runs only the checks whose inputs changed since the commit at which
that check last fully passed; every other check CARRIES its earlier result, with
the git diff as evidence (owner rule, 2026-12-02: "We only need to test modified
code/files").  This module decides which is which.  It never runs a check.

Public API
----------
select(repo, base, head, specs, *, previous_ids=None, global_inputs=()) -> dict
    Partition check specs into ``rerun`` and ``carry``.
production_changed(base, head, test_globs, *, repo=".") -> bool
    True when anything other than the test/doc globs changed (a full-suite
    result may be carried only when this is False).
spec_matches(path, pattern) -> bool
    The one path-matching rule every caller shares.

Check spec (a dict, e.g. one JSON object per check)
---------------------------------------------------
``id``        unique non-empty string.
``targets``   non-empty list of repo-relative paths or globs (the code the check covers).
``inputs``    optional list of extra repo-relative paths/globs (e.g. the tests that run it).
``passed_at`` optional commit at which THIS check last fully passed (overrides ``base``).
``solo``      optional bool — load-sensitive (live loopback / timing); run alone, after the batch.

Matching: a pattern ending in ``/`` matches everything under that directory; any
other pattern is an exact path or an ``fnmatch`` glob (``*`` also crosses ``/``).

Fail-closed (D136)
------------------
An unknown base/head, an option-shaped ref, any git error, ANY unparseable spec, a
``repo`` that is not the top of its git repository, or a pattern that matches no file
puts EVERY check in ``rerun`` and sets ``error``.  A carry is only ever issued on
a diff git actually produced.  Patterns are relative to the repository top; ``\\``
separators and a leading ``./`` are normalized.  When ``head`` is the checked-out
commit the diff is taken against the working tree, so uncommitted edits and
untracked files count as changed.  An index that hides edits (``--skip-worktree``,
sparse checkout, ``--assume-unchanged``) and non-UTF-8 git output also fail closed;
global inputs are judged against each check's own ``passed_at`` diff.

Known limits (not detected — declare such files in ``global_inputs`` or run a full pass):
files git ignores (``.gitignore``) that tests read, and the targets of symlinks (git
diffs only the link itself).

Security note
-------------
Git is spawned with a fixed list argv and ``shell=False``; refs are validated
(no leading ``-``) and passed as positional data, never as the program.
Registered in ``protocol/exec-safety.md``.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

_GIT_TIMEOUT_S = 60


class SelectionError(Exception):
    """A condition under which no carry may be issued (fail-closed)."""


# ---------------------------------------------------------------------------
# git (read-only, pinned argv)
# ---------------------------------------------------------------------------

def _git(repo: str, args: list[str]) -> str:
    """Run one read-only git command in *repo*; raise SelectionError on any failure."""
    try:
        proc = subprocess.run(
            ["git", "-C", repo, "-c", "core.quotepath=off", *args],
            capture_output=True, check=False, timeout=_GIT_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SelectionError(f"git unavailable: {exc.__class__.__name__}") from None
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise SelectionError(f"git {args[0]} failed: {msg[-1] if msg else proc.returncode}")
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise SelectionError(f"git {args[0]}: output is not UTF-8 (non-UTF-8 path?)") from None


def _require_honest_index(repo: str) -> None:
    """Raise SelectionError if git is told to ignore working-tree edits to any tracked file.

    ``--skip-worktree`` (also used by sparse checkout) and ``--assume-unchanged`` hide edits from
    ``git diff``, so a check could carry while its file differs on disk.
    """
    for line in _git(repo, ["ls-files", "-v", "-z"]).split("\0"):
        if line and (line[0] == "S" or line[0].islower()):
            raise SelectionError(f"index hides working-tree edits (skip-worktree/assume-unchanged): {line[2:]}")


def _resolve(repo: str, ref: str) -> str:
    """Resolve *ref* to a full commit SHA, or raise SelectionError."""
    if not isinstance(ref, str) or not ref or ref.startswith("-"):
        raise SelectionError(f"refusing ref {ref!r}")
    return _git(repo, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"]).strip()


def _changed_files(repo: str, base_sha: str, head_sha: str, *, worktree: bool = False) -> list[str]:
    """Sorted repo-relative paths that differ from *base_sha* (renames = delete + add).

    With ``worktree`` the comparison is against the working tree — uncommitted edits and untracked,
    non-ignored files count as changed — because a gate at ``HEAD`` runs on what is on disk.
    """
    if worktree:
        out = _git(repo, ["diff", "--name-only", "--no-renames", "-z", base_sha, "--"])
        out += _git(repo, ["ls-files", "--others", "--exclude-standard", "-z"])
    else:
        out = _git(repo, ["diff", "--name-only", "--no-renames", "-z", base_sha, head_sha, "--"])
    return sorted({p for p in out.split("\0") if p})


def _require_toplevel(repo: str) -> None:
    """Raise SelectionError unless *repo* is the top of its git repository.

    git reports changed paths from the top; patterns relative to a subfolder would never match them
    and every check would carry on stale evidence.
    """
    top = _git(repo, ["rev-parse", "--show-toplevel"]).strip()
    if os.path.normcase(os.path.realpath(top)) != os.path.normcase(os.path.realpath(repo)):
        raise SelectionError(f"repo must be the top of the git repository ({top}), not a subfolder")


def _tracked_files(repo: str) -> list[str]:
    """Paths git tracks in the working tree, plus untracked non-ignored ones."""
    out = _git(repo, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
    return [p for p in out.split("\0") if p]


def normalize_pattern(p: str) -> str:
    """Canonical form of a repo-relative pattern: ``/`` separators, no leading ``./``."""
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


# ---------------------------------------------------------------------------
# Specs and matching
# ---------------------------------------------------------------------------

def spec_matches(path: str, pattern: str) -> bool:
    """Return True if repo-relative *path* is covered by *pattern* (see module doc)."""
    if pattern.endswith("/"):
        return path.startswith(pattern)
    return path == pattern or fnmatch.fnmatchcase(path, pattern)


def _valid_pattern(p: object) -> bool:
    if not isinstance(p, str) or not p.strip():
        return False
    if p.startswith(("/", "\\")) or PureWindowsPath(p).is_absolute() or PureWindowsPath(p).drive:
        return False
    return ".." not in PurePosixPath(p.replace("\\", "/")).parts


def _validate_specs(specs: Sequence[object]) -> list[dict]:
    """Return the specs as dicts, or raise SelectionError naming the first bad one."""
    seen: set[str] = set()
    out: list[dict] = []
    for i, spec in enumerate(specs):
        if not isinstance(spec, Mapping):
            raise SelectionError(f"spec #{i} is not an object")
        cid = spec.get("id")
        if not isinstance(cid, str) or not cid:
            raise SelectionError(f"spec #{i} has no id")
        if cid in seen:
            raise SelectionError(f"spec {cid!r} duplicates an id")
        seen.add(cid)
        for key, required in (("targets", True), ("inputs", False)):
            val = spec.get(key, None if required else [])
            if not isinstance(val, list) or (required and not val):
                raise SelectionError(f"spec {cid!r}: {key} must be a {'non-empty ' if required else ''}list")
            if not all(_valid_pattern(p) for p in val):
                raise SelectionError(f"spec {cid!r}: {key} must be repo-relative, no '..'")
        if not isinstance(spec.get("solo", False), bool):
            raise SelectionError(f"spec {cid!r}: solo must be a bool")
        passed_at = spec.get("passed_at")
        if passed_at is not None and not isinstance(passed_at, str):
            raise SelectionError(f"spec {cid!r}: passed_at must be a string")
        norm = dict(spec)
        norm["targets"] = [normalize_pattern(p) for p in spec["targets"]]
        norm["inputs"] = [normalize_pattern(p) for p in spec.get("inputs", [])]
        out.append(norm)
    return out


def _fallback_id(i: int, spec: object) -> str:
    if isinstance(spec, Mapping) and isinstance(spec.get("id"), str) and spec["id"]:
        return spec["id"]
    return f"#{i}"


def _solo(spec: object) -> bool:
    return isinstance(spec, Mapping) and spec.get("solo") is True


def _rerun(cid: str, reason: str, matched: list[str], solo: bool) -> dict:
    return {"id": cid, "reason": reason, "matched": matched, "solo": solo}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def select(
    repo: str,
    base: str,
    head: str,
    specs: Sequence[object],
    *,
    previous_ids: Iterable[str] | None = None,
    global_inputs: Sequence[str] = (),
) -> dict[str, Any]:
    """Partition *specs* into checks to re-run and checks whose result carries.

    Args:
        repo:          path to the git repository.
        base:          commit of the last full pass (default for every spec).
        head:          commit being gated (must be committed — the gate runs there).
        specs:         check specs (module doc).
        previous_ids:  ids recorded at the last full pass; a spec whose id is
                       absent is a ``new-check`` and re-runs.  ``None`` = unknown,
                       treat every id as known.
        global_inputs: toolchain/dependency/lockfile paths or globs; if any
                       changed, every check re-runs (``global-input-changed``).

    Returns:
        ``{"base", "head", "rerun": [...], "carry": [...], "error"}``.
        Each rerun: ``{id, reason, matched, solo}``.  Each carry:
        ``{id, evidence: {base, head, inputs, changed_files, matched: []}}``.
        Order follows *specs*.  On any failure every check is in ``rerun`` and
        ``error`` says why.
    """
    def fail_all(msg: str) -> dict[str, Any]:
        return {
            "base": base, "head": head, "carry": [], "error": msg,
            "rerun": [_rerun(_fallback_id(i, s), "fail-closed", [], _solo(s))
                      for i, s in enumerate(specs)],
        }

    try:
        checked = _validate_specs(specs)
        if not all(_valid_pattern(p) for p in global_inputs):
            raise SelectionError("spec: global_inputs must be repo-relative, no '..'")
    except SelectionError as exc:
        msg = str(exc)
        return fail_all(msg if msg.startswith("spec") else f"spec error: {msg}")

    global_inputs = [normalize_pattern(g) for g in global_inputs]
    try:
        _require_toplevel(repo)
        _require_honest_index(repo)
        head_sha = _resolve(repo, head)
        worktree = head_sha == _resolve(repo, "HEAD")
        diffs: dict[str, tuple[str, list[str]]] = {}

        def diff_for(ref: str) -> tuple[str, list[str]]:
            if ref not in diffs:
                sha = _resolve(repo, ref)
                diffs[ref] = (sha, _changed_files(repo, sha, head_sha, worktree=worktree))
            return diffs[ref]

        base_sha, _base_changed = diff_for(base)
        for spec in checked:
            if spec.get("passed_at"):
                diff_for(spec["passed_at"])
        files = _tracked_files(repo)
        for spec in checked:
            for pat in [*spec["targets"], *spec["inputs"]]:
                if not any(spec_matches(f, pat) for f in files):
                    raise SelectionError(f"spec {spec['id']!r}: pattern {pat!r} matches no file in the repo")
        for g in global_inputs:
            if not any(spec_matches(f, g) for f in files):
                raise SelectionError(f"global_inputs pattern {g!r} matches no file in the repo")
    except SelectionError as exc:
        return fail_all(str(exc))

    known = None if previous_ids is None else set(previous_ids)
    rerun: list[dict] = []
    carry: list[dict] = []
    for spec in checked:
        cid, solo = spec["id"], spec.get("solo", False)
        patterns = [*spec["targets"], *spec.get("inputs", [])]
        check_base, changed = diffs[spec.get("passed_at") or base]
        # global inputs are judged against THIS check's own base (passed_at may be older than base)
        global_hit = sorted(p for p in changed if any(spec_matches(p, g) for g in global_inputs))
        matched = [p for p in changed if any(spec_matches(p, pat) for pat in patterns)]
        if global_hit:
            rerun.append(_rerun(cid, "global-input-changed", global_hit, solo))
        elif known is not None and cid not in known:
            rerun.append(_rerun(cid, "new-check", [], solo))
        elif matched:
            rerun.append(_rerun(cid, "input-changed", matched, solo))
        else:
            carry.append({"id": cid, "evidence": {
                "base": check_base, "head": head_sha, "inputs": patterns,
                "changed_files": changed, "matched": [],
            }})
    return {"base": base_sha, "head": head_sha, "rerun": rerun, "carry": carry, "error": None}


def production_changed(
    base: str, head: str, test_globs: Sequence[str], *, repo: str = "."
) -> bool:
    """True if any file outside *test_globs* (tests, docs) changed between base and head.

    A full-suite result recorded at *base* may be carried only when this is
    False — and the changed test files themselves still run.  Fail-closed: any
    git error or unresolvable ref returns True.
    """
    try:
        changed = _changed_files(repo, _resolve(repo, base), _resolve(repo, head))
    except SelectionError:
        return True
    return any(not any(spec_matches(p, g) for g in test_globs) for p in changed)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Delta-gate selection: which checks re-run, which carry.")
    ap.add_argument("--repo", default=".", help="git repository (default: .)")
    ap.add_argument("--base", required=True, help="commit of the last full pass")
    ap.add_argument("--head", default="HEAD", help="commit being gated (default: HEAD)")
    ap.add_argument("--specs", required=True, help="JSON file: a list of check specs")
    ap.add_argument("--previous-ids", help="JSON file: list of check ids recorded at the last full pass")
    ap.add_argument("--global-input", action="append", default=[],
                    help="toolchain/dependency/lockfile path or glob (repeatable)")
    ap.add_argument("--test-glob", action="append", default=None,
                    help="test/doc glob; adds production_changed to the output (repeatable)")
    ap.add_argument("--json", action="store_true", help="emit JSON (sorted keys)")
    return ap


def _safe_input_path(raw: str) -> Path:
    """Reject a ``..`` segment (CWE-23, mirrors gate_emit._safe_path), then resolve."""
    p = Path(raw)
    if any(part == ".." for part in p.parts):
        raise ValueError(f"refusing path with '..' traversal: {raw!r}")
    return p.resolve()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.  Exit 0 on a clean selection, 1 when it failed closed."""
    args = _build_parser().parse_args(argv)
    try:
        with _safe_input_path(args.specs).open(encoding="utf-8") as fh:
            specs = json.load(fh)
        previous = None
        if args.previous_ids:
            with _safe_input_path(args.previous_ids).open(encoding="utf-8") as fh:
                previous = json.load(fh)
        if not isinstance(specs, list) or (previous is not None and not isinstance(previous, list)):
            raise ValueError("specs and previous-ids must be JSON lists")
    except (OSError, ValueError) as exc:
        print(f"delta_select: cannot read input: {exc}", file=sys.stderr)
        return 2
    result = select(args.repo, args.base, args.head, specs,
                    previous_ids=previous, global_inputs=args.global_input)
    if args.test_glob is not None:
        result["production_changed"] = production_changed(
            args.base, args.head, args.test_glob, repo=args.repo)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for r in result["rerun"]:
            print(f"RERUN {r['id']}  ({r['reason']}{', solo' if r['solo'] else ''})")
        for c in result["carry"]:
            print(f"CARRY {c['id']}  (no input changed {c['evidence']['base'][:12]}..{c['evidence']['head'][:12]})")
        if result["error"]:
            print(f"fail-closed: {result['error']}", file=sys.stderr)
    return 1 if result["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
