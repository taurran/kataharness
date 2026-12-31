"""kata_config.py — the GB12 core-config load-guard (BURN-D).

The mechanism behind the kata-orchestrate Preconditions promise that a PRESENT
``kata.config`` naming a non-existent ``mode``, a ``tiers[family]`` with no
``kata-<family>-<tier>`` skill, or a ``modules[]`` entry with no provider skill
is a **STOP + escalate**, never a guessed default (D45/GB12 — a stale or
hand-edited config on a re-entrant run is exactly the drift the harness exists
to prevent).

Style-matched to :func:`kata_models.validate_advisor_block`: RAISES
``ValueError`` on ANY malformed field so the load-guard STOPs and escalates;
a present-but-broken value is NEVER silently coerced to a default.  Absent
keys PASS — the documented default applies (``mode`` absent ⇒ ``"standard"``,
D25) and backward compatibility holds.

Scope, stated exactly (GRILL-LEDGER Amendment 6):

* ``mode`` — present ⇒ must be one of ``essential | standard | advanced``.
* ``tiers`` — present ⇒ every ``tiers[family]`` value must name a
  ``kata-<family>-<tier>`` skill in *available_skills*, with the ONE legal
  carve-out ``tiers["kata-grill"] == "skip"`` (the grill-skip rung, D71/D73).
* ``modules`` — present ⇒ every entry must have a provider skill.  Provider
  resolution follows the on-disk mechanism (protocol/config.md §Optional
  modules + validate_skills.check_tags_namespace): a module is PROVIDED iff
  some discovered skill carries the frontmatter tag ``kata/module/<module>``.
  There is no name-convention from module key to provider skill name
  (``kata/module/debug`` → ``kata-comprehend``), so the tag set — not the
  name set — answers the question; that is why this validator takes
  *provided_modules* alongside *available_skills* (see the note below).
  Both documented entry forms are accepted: the modules table's full
  ``kata/module/<x>`` key and the schema example's short ``<x>`` — both
  normalize to the tag.
* ``testRunners`` — present ⇒ :func:`validate_test_runners` (L43).
* ``min_free_gb`` — present ⇒ a number of GB, 0 or more (bounded-disk B5).
* ``rebuildable`` — present ⇒ a list of plain folder names (L20).
* ``effort`` — EXPLICITLY OUT OF SCOPE: protocol/config.md disclaims its own
  ``reasoning`` enum ("indicative, not an API contract").  Not validated here.
* Malformed JSON — the CALLER's read step owns that; this function receives a
  parsed value.
* Every OTHER config key is outside this validator: config.md is a growing
  key registry and each strictly-validated sibling field has its own named
  validator (``kata_roles.resolve_roles``, ``kata_telemetry.validate_inline_eval``,
  ``kata_risk.resolve_inline_eval_params``, ``kata_models.validate_advisor_block``,
  ``kata_models.validate_anchor``).  Unknown-key rejection here would break
  every future additive field — deliberately not done.

PURE by contract: no subprocess, no network, no filesystem.  The caller
produces the two input sets — ``validate_skills.load_skills()`` discovers the
skill tree; :func:`available_from_skills` derives both sets from its output.

Determinism Doctrine: sets never drive output order — every set rendered into
an error message is ``sorted()`` first.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import PureWindowsPath

#: The unified tier+module axis (D24a); default "standard" when absent (D25).
VALID_MODES: frozenset[str] = frozenset({"essential", "standard", "advanced"})

#: The frontmatter-tag namespace that declares module provision (STANDARDS §1.1).
MODULE_TAG_PREFIX = "kata/module/"

#: The ONE legal non-skill tier value: the grill-skip rung (D71/D73).
GRILL_FAMILY = "kata-grill"
GRILL_SKIP = "skip"

#: The kinds of a declared test runner (L43).
RUNNER_KINDS: frozenset[str] = frozenset({"vitest", "jest", "pytest", "other"})

#: These kinds get options added, so their command must be a list.
LIST_COMMAND_KINDS: frozenset[str] = frozenset({"vitest", "jest"})

_RUNNER_KEYS: frozenset[str] = frozenset({"id", "kind", "command", "cwd"})

#: A runner id is part of its report's file name.
_RUNNER_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def validate_core_config(
    config: dict,
    available_skills: set[str],
    provided_modules: set[str],
) -> None:
    """Fail-closed shape guard for a PRESENT ``kata.config`` (GB12/D45).

    Args:
        config: The parsed ``kata.config`` JSON object.  The absent-file case
            (⇒ assume Standard, D25) is the caller's branch and never reaches
            this guard — mirroring ``validate_advisor_block``'s absent-block
            contract.
        available_skills: Discovered skill NAMES (not paths) — e.g.
            ``{s.name for s in validate_skills.load_skills()}``.
        provided_modules: Discovered ``kata/module/<x>`` frontmatter tags —
            the on-disk provider declarations.  Derive both sets at once via
            :func:`available_from_skills`.

    Raises:
        ValueError: Any malformed in-scope field, naming the offending
            key/value — the load-guard STOPs and escalates; never a silent
            coercion to a default.
    """
    if not isinstance(config, dict):
        raise ValueError(
            f"kata.config must be a dict, got {type(config).__name__}"
        )

    # mode — absent ⇒ "standard" (D25) applies; present ⇒ strict enum.
    if "mode" in config:
        mode = config["mode"]
        if not isinstance(mode, str) or mode not in VALID_MODES:
            raise ValueError(
                f"kata.config.mode must be one of {sorted(VALID_MODES)} "
                f"when present, got {mode!r}"
            )

    # tiers — absent family ⇒ the mode's default tier; a present value must
    # name a real kata-<family>-<tier> skill (grill-skip excepted).
    if "tiers" in config:
        tiers = config["tiers"]
        if not isinstance(tiers, dict):
            raise ValueError(
                f"kata.config.tiers must be a dict, got {type(tiers).__name__}"
            )
        for family in sorted(tiers):
            tier = tiers[family]
            if not isinstance(family, str) or not isinstance(tier, str):
                raise ValueError(
                    f"kata.config.tiers entries must be str -> str, "
                    f"got {family!r}: {tier!r}"
                )
            if family == GRILL_FAMILY and tier == GRILL_SKIP:
                continue  # the grill-skip rung (D71/D73) — the ONE carve-out
            if f"{family}-{tier}" not in available_skills:
                raise ValueError(
                    f"kata.config.tiers[{family!r}] = {tier!r} names no "
                    f"'{family}-{tier}' skill — a present-but-broken tier is "
                    f"never guessed over (GB12/D45)"
                )

    # modules — every entry must have a provider skill (a skill tagged
    # kata/module/<module>).  Full and short forms both accepted.
    if "modules" in config:
        modules = config["modules"]
        if not isinstance(modules, list):
            raise ValueError(
                f"kata.config.modules must be a list, got {type(modules).__name__}"
            )
        unprovided: list[str] = []
        for entry in modules:
            if not isinstance(entry, str):
                raise ValueError(
                    f"kata.config.modules entries must be str, got {entry!r}"
                )
            tag = entry if entry.startswith(MODULE_TAG_PREFIX) else MODULE_TAG_PREFIX + entry
            if tag not in provided_modules:
                unprovided.append(entry)
        if unprovided:
            raise ValueError(
                "kata.config.modules entr(y/ies) with no provider skill "
                f"(no skill tagged {MODULE_TAG_PREFIX}<module>): "
                f"{sorted(unprovided)!r} — a module key with no matching "
                "provider is a load-guard STOP (fail-closed, D45)"
            )

    validate_test_runners(config)

    # min_free_gb — how much room a drive keeps; 0 turns the check off (bounded-disk B5).
    room = config.get("min_free_gb", 0)
    if isinstance(room, bool) or not isinstance(room, (int, float)) or not 0 <= room < float("inf"):
        raise ValueError(f"kata.config.min_free_gb must be a number of GB, 0 or more, got {room!r}")

    # rebuildable — plain folder names; the cleanup compares them with names.
    rebuildable = config.get("rebuildable", [])
    if not isinstance(rebuildable, list):
        raise ValueError(
            f"kata.config.rebuildable must be a list, got {type(rebuildable).__name__}"
        )
    for name in rebuildable:
        if not isinstance(name, str) or name.strip() in ("", ".", "..") or re.search(r"[/\\]", name):
            raise ValueError(
                f"kata.config.rebuildable entries must be plain folder names, got {name!r}"
            )


def validate_test_runners(config: dict) -> list[dict]:
    """Validate ``testRunners`` of a parsed ``kata.config`` and return its entries (L43).

    An entry is ``{"id", "kind", "command", "cwd"}``; only ``cwd`` may be left out.
    ``kind`` is one of :data:`RUNNER_KINDS`. ``command`` is a list of arguments or a
    text; ``vitest`` and ``jest`` need a list. ``cwd`` is a folder below the project root,
    written with forward slashes. An unknown key raises too: a misspelled ``cwd`` would
    otherwise run the tests of another folder.

    Raises:
        ValueError: Any bad value, naming the entry.
    """
    runners = config.get("testRunners", [])
    if not isinstance(runners, list):
        raise ValueError(
            f"kata.config.testRunners must be a list, got {type(runners).__name__}"
        )
    seen: set[str] = set()
    for index, runner in enumerate(runners):
        where = f"kata.config.testRunners[{index}]"
        if not isinstance(runner, dict):
            raise ValueError(f"{where} must be a dict, got {type(runner).__name__}")
        unknown = sorted(str(key) for key in set(runner) - _RUNNER_KEYS)
        if unknown:
            raise ValueError(f"{where} has unknown keys {unknown!r}")

        runner_id = runner.get("id")
        if not isinstance(runner_id, str) or not _RUNNER_ID_RE.fullmatch(runner_id):
            raise ValueError(
                f"{where}.id must be letters, digits, '.', '_' or '-', got {runner_id!r}"
            )
        if runner_id.casefold() in seen:  # some file systems ignore case
            raise ValueError(f"{where}.id {runner_id!r} is used twice")
        seen.add(runner_id.casefold())

        kind = runner.get("kind")
        if not isinstance(kind, str) or kind not in RUNNER_KINDS:
            raise ValueError(f"{where}.kind must be one of {sorted(RUNNER_KINDS)}, got {kind!r}")

        command = runner.get("command")
        if isinstance(command, list):
            if not command or not all(isinstance(part, str) for part in command) or not command[0].strip():
                raise ValueError(f"{where}.command must be a list of texts, got {command!r}")
        elif kind in LIST_COMMAND_KINDS:
            raise ValueError(f"{where}.command must be a list for {kind}, got {command!r}")
        elif not isinstance(command, str) or not command.strip():
            raise ValueError(f"{where}.command must be a list or a text, got {command!r}")

        cwd = runner.get("cwd", ".")
        if (
            not isinstance(cwd, str)
            or not cwd.strip()
            or "\\" in cwd
            or cwd.startswith("/")
            or PureWindowsPath(cwd).drive
            or ".." in cwd.split("/")
        ):
            raise ValueError(f"{where}.cwd must be a folder below the project root, got {cwd!r}")
    return runners


def available_from_skills(skills: Iterable) -> tuple[set[str], set[str]]:
    """Derive ``(available_skills, provided_modules)`` from discovered skills.

    The producer bridge over ``validate_skills.load_skills()`` output — pure
    over data (no I/O here; discovery already happened).  Accepts any iterable
    of objects with ``.name`` and ``.frontmatter`` (duck-typed to
    ``validate_skills.Skill``).

    Args:
        skills: Discovered skill records (``validate_skills.load_skills()``).

    Returns:
        ``(names, module_tags)`` — skill names, and every frontmatter tag
        under ``kata/module/``.
    """
    names: set[str] = set()
    provided: set[str] = set()
    for skill in skills:
        names.add(skill.name)
        for tag in skill.frontmatter.get("tags") or []:
            if str(tag).startswith(MODULE_TAG_PREFIX):
                provided.add(str(tag))
    return names, provided
