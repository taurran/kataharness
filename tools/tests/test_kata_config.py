"""test_kata_config.py — TDD suite for the GB12 core-config load-guard (BURN-D).

The defect: skills/coordinate/kata-orchestrate/SKILL.md promised fail-closed
validation of a present kata.config's ``mode`` / ``tiers`` / ``modules`` with no
named mechanism behind the promise. ``kata_config.validate_core_config`` is that
mechanism. Style-matched to ``kata_models.validate_advisor_block``: RAISES
``ValueError`` on any malformed field so the load-guard STOPs and escalates;
absent keys pass (documented defaults apply — ``mode`` absent ⇒ "standard", D25).

Out of scope BY CONTRACT (GRILL-LEDGER Amendment 6): ``effort.reasoning``
(protocol/config.md:15 disclaims its own enum — "indicative, not an API
contract") and malformed-JSON detection (the caller's read step owns that).

Run:
    cd tools && uv run pytest tests/test_kata_config.py -v
"""
from __future__ import annotations

import pytest

import kata_config as kc

# ---------------------------------------------------------------------------
# Fixtures — a realistic available-skills surface (names + provided module tags)
# ---------------------------------------------------------------------------

AVAILABLE: set[str] = {
    "kata-grill-essential", "kata-grill-standard", "kata-grill-advanced",
    "kata-review-essential", "kata-review-standard", "kata-review-advanced",
    "kata-plan-essential", "kata-plan-standard", "kata-plan-advanced",
    "kata-diagnose-light", "kata-diagnose-full",
    "kata-slop-check", "kata-comprehend", "kata-benchmark-report",
    "kata-orchestrate", "kata-evaluate",
}

PROVIDED: set[str] = {
    "kata/module/slop",
    "kata/module/debug",
    "kata/module/benchmark",
    "kata/module/quality",
}


def validate(config: dict) -> None:
    """Shorthand: validate *config* against the fixture surface."""
    kc.validate_core_config(config, AVAILABLE, PROVIDED)


# ---------------------------------------------------------------------------
# 1. Valid configs pass
# ---------------------------------------------------------------------------

class TestValidConfigsPass:
    def test_fully_valid_config_passes(self):
        validate({
            "mode": "standard",
            "tiers": {"kata-grill": "advanced", "kata-diagnose": "light"},
            "modules": ["kata/module/slop", "kata/module/debug"],
        })

    def test_empty_config_passes(self):
        """Absent keys ⇒ documented defaults apply (mode ⇒ standard, D25)."""
        validate({})

    def test_absent_mode_passes(self):
        validate({"tiers": {"kata-review": "essential"}})

    def test_absent_tiers_and_modules_pass(self):
        validate({"mode": "essential"})

    def test_unvalidated_registry_keys_are_ignored(self):
        """config.md is a growing key registry — keys outside this validator's
        scope (effort, target, delivery, ...) must not raise here; each has its
        own named validator or is disclaimed (effort.reasoning)."""
        validate({
            "mode": "advanced",
            "effort": {"model": "whatever", "reasoning": "not-an-enum-value"},
            "runShape": "individual",
            "target": {"kind": "greenfield"},
        })

    def test_empty_modules_list_passes(self):
        validate({"modules": []})

    def test_empty_tiers_dict_passes(self):
        validate({"tiers": {}})


# ---------------------------------------------------------------------------
# 2. mode — {"essential", "standard", "advanced"} or absent
# ---------------------------------------------------------------------------

class TestMode:
    @pytest.mark.parametrize("mode", ["essential", "standard", "advanced"])
    def test_each_valid_mode_passes(self, mode):
        validate({"mode": mode})

    def test_unknown_mode_raises_and_names_the_value(self):
        with pytest.raises(ValueError, match=r"mode.*'turbo'"):
            validate({"mode": "turbo"})

    def test_case_variant_mode_raises(self):
        """Never a silent coercion (D45/GB12)."""
        with pytest.raises(ValueError, match="mode"):
            validate({"mode": "Standard"})

    def test_non_string_mode_raises(self):
        with pytest.raises(ValueError, match="mode"):
            validate({"mode": 2})


# ---------------------------------------------------------------------------
# 3. tiers — every tiers[family] must name a kata-<family>-<tier> skill,
#    with the ONE grill-skip carve-out (D71/D73)
# ---------------------------------------------------------------------------

class TestTiers:
    def test_known_tier_passes(self):
        validate({"tiers": {"kata-grill": "essential"}})

    def test_grill_skip_carveout_passes(self):
        validate({"tiers": {"kata-grill": "skip"}})

    def test_unknown_tier_raises_and_names_family_and_tier(self):
        with pytest.raises(ValueError, match=r"kata-grill.*'ultra'"):
            validate({"tiers": {"kata-grill": "ultra"}})

    def test_skip_on_non_grill_family_raises(self):
        """'skip' is legal ONLY for kata-grill (D71) — kata-review-skip is not a skill."""
        with pytest.raises(ValueError, match=r"kata-review.*'skip'"):
            validate({"tiers": {"kata-review": "skip"}})

    def test_unknown_family_raises(self):
        """An unknown family can name no kata-<family>-<tier> skill."""
        with pytest.raises(ValueError, match=r"kata-nonesuch"):
            validate({"tiers": {"kata-nonesuch": "standard"}})

    def test_diagnose_two_tier_family_passes(self):
        validate({"tiers": {"kata-diagnose": "full"}})

    def test_three_tier_value_on_two_tier_family_raises(self):
        """kata-diagnose has light|full only — 'standard' names no skill."""
        with pytest.raises(ValueError, match=r"kata-diagnose.*'standard'"):
            validate({"tiers": {"kata-diagnose": "standard"}})

    def test_non_dict_tiers_raises(self):
        with pytest.raises(ValueError, match="tiers"):
            validate({"tiers": ["kata-grill"]})

    def test_non_string_tier_value_raises(self):
        with pytest.raises(ValueError, match="tiers"):
            validate({"tiers": {"kata-grill": 3}})


# ---------------------------------------------------------------------------
# 4. modules — every entry must have a provider skill (a skill tagged
#    kata/module/<module>); short and full forms both accepted
# ---------------------------------------------------------------------------

class TestModules:
    def test_full_form_module_with_provider_passes(self):
        validate({"modules": ["kata/module/debug"]})

    def test_short_form_module_with_provider_passes(self):
        """protocol/config.md's own schema example uses short names
        ('quality', ...); the modules table uses full kata/module/<x> keys.
        Both documented forms are accepted; both resolve to the tag."""
        validate({"modules": ["debug", "slop"]})

    def test_module_without_provider_raises_and_names_the_entry(self):
        with pytest.raises(ValueError, match=r"kata/module/nonesuch"):
            validate({"modules": ["kata/module/nonesuch"]})

    def test_short_form_without_provider_raises(self):
        with pytest.raises(ValueError, match=r"'bakeoff'"):
            validate({"modules": ["bakeoff"]})

    def test_non_list_modules_raises(self):
        with pytest.raises(ValueError, match="modules"):
            validate({"modules": "kata/module/debug"})

    def test_non_string_module_entry_raises(self):
        with pytest.raises(ValueError, match="modules"):
            validate({"modules": [42]})


# ---------------------------------------------------------------------------
# 5. Top-level shape + determinism
# ---------------------------------------------------------------------------

class TestShapeAndDeterminism:
    def test_non_dict_config_raises(self):
        with pytest.raises(ValueError, match="dict"):
            validate(["mode", "standard"])

    def test_multi_error_message_order_is_sorted(self):
        """Determinism Doctrine: sets never drive output order — with two
        unprovided modules, the error names them in sorted order."""
        with pytest.raises(ValueError) as exc:
            validate({"modules": ["zzz-mod", "aaa-mod"]})
        msg = str(exc.value)
        assert msg.index("aaa-mod") < msg.index("zzz-mod")


# ---------------------------------------------------------------------------
# 6. available_from_skills — the producer bridge over load_skills() output
# ---------------------------------------------------------------------------

class _StubSkill:
    """Duck-typed stand-in for validate_skills.Skill (.name + .frontmatter)."""

    def __init__(self, name: str, tags: list[str] | None = None):
        self.name = name
        self.frontmatter = {"tags": tags} if tags is not None else {}


class TestAvailableFromSkills:
    def test_derives_names_and_module_tags(self):
        skills = [
            _StubSkill("kata-slop-check", ["kata/evaluate", "kata/module/slop"]),
            _StubSkill("kata-grill-standard", ["kata/plan", "kata/spine", "kata/tier/standard"]),
            _StubSkill("kata-comprehend", ["kata/plan", "kata/module/debug"]),
        ]
        names, provided = kc.available_from_skills(skills)
        assert names == {"kata-slop-check", "kata-grill-standard", "kata-comprehend"}
        assert provided == {"kata/module/slop", "kata/module/debug"}

    def test_missing_tags_key_is_tolerated(self):
        names, provided = kc.available_from_skills([_StubSkill("kata-evaluate")])
        assert names == {"kata-evaluate"}
        assert provided == set()

    def test_round_trip_with_validator(self):
        skills = [
            _StubSkill("kata-grill-standard", ["kata/plan", "kata/spine"]),
            _StubSkill("kata-slop-check", ["kata/evaluate", "kata/module/slop"]),
        ]
        names, provided = kc.available_from_skills(skills)
        kc.validate_core_config(
            {"mode": "standard", "tiers": {"kata-grill": "standard"},
             "modules": ["kata/module/slop"]},
            names, provided,
        )
        with pytest.raises(ValueError, match=r"kata/module/debug"):
            kc.validate_core_config({"modules": ["kata/module/debug"]}, names, provided)


# ---------------------------------------------------------------------------
# testRunners (L43) and rebuildable (L20)
# ---------------------------------------------------------------------------

def runner(**changes) -> dict:
    entry = {"id": "web", "kind": "vitest", "command": ["npx", "vitest", "run"], "cwd": "web", **changes}
    return {key: value for key, value in entry.items() if value is not ...}


class TestTestRunners:
    def test_a11_5_the_example_of_the_design_passes_and_is_returned(self):
        config = {
            "testRunners": [runner(), {"id": "tools", "kind": "pytest", "command": "uv run pytest -q", "cwd": "tools"}],
            "rebuildable": [".turbo"],
        }
        validate(config)
        assert kc.validate_test_runners(config) == config["testRunners"]

    def test_a11_5_absent_and_empty_mean_nothing_declared(self):
        assert kc.validate_test_runners({}) == kc.validate_test_runners({"testRunners": []}) == []

    @pytest.mark.parametrize("entry", [
        runner(cwd=...), runner(cwd="."), runner(cwd="packages/web"), runner(cwd="..web"),
        runner(kind="jest", id="a.b_c-1"),
        runner(kind="pytest", command=["pytest"]), runner(kind="other", command="make test"),
        runner(kind="other", command=["make", ""]),
    ])
    def test_a11_5_good_entries_pass(self, entry):
        validate({"testRunners": [entry]})

    @pytest.mark.parametrize("entry, words", [
        ("web", "must be a dict"),
        (runner(cmd="x"), "unknown keys"),
        (runner(id=...), "id"), (runner(id=""), "id"), (runner(id=1), "id"),
        (runner(id="../x"), "id"), (runner(id="a/b"), "id"), (runner(id="web~1"), "id"),
        (runner(id=".web"), "id"), (runner(id="web\n"), "id"),
        (runner(kind=...), "kind"), (runner(kind="mocha"), "kind"), (runner(kind=["vitest"]), "kind"),
        (runner(command=...), "command must be a list for vitest"),
        (runner(command="npx vitest run"), "command must be a list for vitest"),
        (runner(kind="jest", command="npx jest"), "command must be a list for jest"),
        (runner(command=[]), "command"), (runner(command=["npx", 1]), "command"), (runner(command=[" "]), "command"),
        (runner(kind="pytest", command=" "), "command"), (runner(kind="other", command=None), "command"),
        (runner(cwd=None), "cwd"), (runner(cwd=""), "cwd"), (runner(cwd="/web"), "cwd"),
        (runner(cwd="web/../.."), "cwd"), (runner(cwd="C:/web"), "cwd"), (runner(cwd="a\\b"), "cwd"),
    ])
    def test_a11_5_bad_entries_raise_and_are_named(self, entry, words):
        with pytest.raises(ValueError, match=rf"testRunners\[1\].*{words}"):
            validate({"testRunners": [runner(id="first"), entry]})

    def test_a11_5_an_id_is_used_once_whatever_its_case(self):
        with pytest.raises(ValueError, match="used twice"):
            validate({"testRunners": [runner(), runner(id="WEB")]})

    @pytest.mark.parametrize("value", [None, {}, "vitest"])
    def test_a11_5_a_wrong_type_raises(self, value):
        with pytest.raises(ValueError, match="testRunners must be a list"):
            validate({"testRunners": value})


class TestRebuildable:
    def test_a11_5_plain_folder_names_pass(self):
        validate({"rebuildable": [".turbo", "out", ".svelte-kit"]})
        validate({"rebuildable": []})

    @pytest.mark.parametrize("value", [None, ".turbo", {".turbo": True}])
    def test_a11_5_a_wrong_type_raises(self, value):
        with pytest.raises(ValueError, match="rebuildable must be a list"):
            validate({"rebuildable": value})

    @pytest.mark.parametrize("name", ["", " ", ".", "..", "a/b", "/a", "a\\b", 1, None])
    def test_a11_5_anything_but_a_name_raises(self, name):
        with pytest.raises(ValueError, match="plain folder names"):
            validate({"rebuildable": [".turbo", name]})
