"""Tests for kata_roles.py — the multi-model roles routing resolver (N4)."""

from __future__ import annotations

import pytest

import kata_roles as kr


def test_absent_block_all_on_host():
    resolved = kr.resolve_roles(None, [], host_platform="claude")
    assert set(resolved) == kr.ROLE_GROUPS
    assert all(v["platform"] == "claude" for v in resolved.values())
    assert kr.is_multimodal(resolved, "claude") is False


def test_override_routes_role(host="claude"):
    block = {"validator": {"platform": "codex", "model": "gpt-5-codex"}}
    resolved = kr.resolve_roles(block, ["codex"], host_platform=host)
    assert resolved["validator"] == {"platform": "codex", "model": "gpt-5-codex"}
    assert resolved["coder"]["platform"] == "claude"  # unset → host
    assert kr.is_multimodal(resolved, host) is True


def test_unknown_role_rejected():
    with pytest.raises(ValueError, match="unknown role"):
        kr.resolve_roles({"banana": {"platform": "codex"}}, ["codex"])


def test_unconfirmed_platform_rejected():
    with pytest.raises(ValueError, match="not confirmed"):
        kr.resolve_roles({"validator": {"platform": "codex"}}, confirmed_platforms=[])


def test_host_always_confirmed():
    # routing a role explicitly to the host needs no confirmation entry
    resolved = kr.resolve_roles({"coder": {"platform": "claude"}}, [], host_platform="claude")
    assert resolved["coder"]["platform"] == "claude"


def test_non_dict_assignment_rejected():
    with pytest.raises(ValueError, match="must be an object"):
        kr.resolve_roles({"validator": "codex"}, ["codex"])


def test_effort_preserved():
    # validator is routable off-host (evaluator/orchestrator are host-only, LD11)
    block = {"validator": {"platform": "codex", "model": "m", "effort": "low"}}
    resolved = kr.resolve_roles(block, ["codex"])
    assert resolved["validator"]["effort"] == "low"


def test_host_only_roles_reject_off_host():
    """Red-team: orchestrator/evaluator MUST fail-closed when routed off-host (LD11).

    Was a doc-vs-code lie: config.md promised fail-closed validation, but
    resolve_roles silently accepted then dropped these assignments."""
    for role in ("orchestrator", "evaluator"):
        with pytest.raises(ValueError, match="must run on the conducting host"):
            kr.resolve_roles({role: {"platform": "codex"}}, ["codex"])


def test_host_only_roles_allowed_on_host():
    """Explicitly pinning a host-only role to the host is fine (no-op)."""
    resolved = kr.resolve_roles({"evaluator": {"platform": "claude"}}, ["codex"])
    assert resolved["evaluator"]["platform"] == "claude"


# ---------------------------------------------------------------------------
# codex-host-parity: Codex conducts (L1), models on Codex (L39)
# ---------------------------------------------------------------------------

def test_l1_codex_conducts_with_every_role_on_codex():
    block = {role: {"platform": "codex"} for role in kr.ROLE_GROUPS}
    assert kr.resolve_roles(block, [], host_platform="codex") == block
    assert kr.resolve_roles(None, [], host_platform="codex") == block


@pytest.mark.parametrize("role", sorted(kr.ROLE_GROUPS - kr.HOST_ONLY_ROLES))
def test_l1_codex_conductor_offers_only_codex_workers(role):
    """Refused also for a confirmed platform, and never with the advice to confirm it."""
    for confirmed in ([], ["claude", "kiro"]):
        for platform in ("claude", "kiro"):
            with pytest.raises(ValueError, match="only Codex workers are offered"):
                kr.resolve_roles({role: {"platform": platform}}, confirmed, host_platform="codex")


@pytest.mark.parametrize("role", sorted(kr.HOST_ONLY_ROLES))
def test_l1_host_only_roles_stay_on_a_codex_conductor(role):
    with pytest.raises(ValueError, match="must run on the conducting host 'codex'"):
        kr.resolve_roles({role: {"platform": "claude"}}, ["claude"], host_platform="codex")


def test_l1_other_hosts_still_offer_confirmed_platforms():
    resolved = kr.resolve_roles({"coder": {"platform": "kiro"}}, ["kiro"], host_platform="claude")
    assert resolved["coder"] == {"platform": "kiro"}


def test_l39_model_rule():
    assert kr.codex_model(None) == kr.codex_model("") == kr.codex_model("  ") == (None, None)
    assert kr.codex_model("gpt-5-codex") == ("gpt-5-codex", None)
    model, note = kr.codex_model("anchor-1")
    assert model is None and "anchor-1" in note and "ignored" in note
    for name in ("claude-opus-5", "claude-3-5-sonnet@20240620", "haiku", "Opus"):
        with pytest.raises(ValueError, match="Claude model"):
            kr.codex_model(name)


def test_l39_applies_to_every_role_when_codex_conducts():
    block = {
        "coder": {"model": "anchor-1", "effort": "low"},
        "validator": {"model": "gpt-5-codex"},
    }
    resolved = kr.resolve_roles(block, [], host_platform="codex", anchor="opus", family="anthropic")
    note = resolved["coder"].pop("modelNote")
    assert "anchor-1" in note and resolved["coder"] == {"platform": "codex", "effort": "low"}
    assert resolved["validator"] == {"platform": "codex", "model": "gpt-5-codex"}
    with pytest.raises(ValueError, match="Claude model"):
        kr.resolve_roles({"coder": {"model": "claude-opus-5"}}, [], host_platform="codex")


# ---------------------------------------------------------------------------
# dispatch-authoring: design-author / plan-author (DESIGN §4.1, T1)
# ---------------------------------------------------------------------------

def test_role_groups_includes_dispatch_authoring_roles():
    """ROLE_GROUPS gains exactly the two new roles — additive, closed-enum (DESIGN §6)."""
    assert kr.ROLE_GROUPS == frozenset({
        "coder", "validator", "researcher", "orchestrator", "evaluator",
        "design-author", "plan-author",
    })


def test_dispatch_authoring_roles_not_host_only():
    """Neither new role is in HOST_ONLY_ROLES (DESIGN §4.1) — they may route off-host."""
    assert "design-author" not in kr.HOST_ONLY_ROLES
    assert "plan-author" not in kr.HOST_ONLY_ROLES


def test_design_author_resolves_to_confirmed_platform():
    resolved = kr.resolve_roles({"design-author": {"platform": "codex"}}, ["codex"])
    assert resolved["design-author"]["platform"] == "codex"


def test_design_author_unconfirmed_platform_rejected():
    """Same fail-closed confirm check as every other role — no special-casing bypasses it."""
    with pytest.raises(ValueError, match="not confirmed"):
        kr.resolve_roles({"design-author": {"platform": "codex"}}, confirmed_platforms=[])


def test_plan_author_resolves_to_confirmed_platform():
    resolved = kr.resolve_roles({"plan-author": {"platform": "codex"}}, ["codex"])
    assert resolved["plan-author"]["platform"] == "codex"


# ---------------------------------------------------------------------------
# PART 1: relative model tokens (DESIGN D59)
# ---------------------------------------------------------------------------
import kata_models as km  # noqa: E402 — imported after the existing tests for grouping clarity

_CONFIRMED_CODEX = ["codex"]


class TestRelativeModelTokens:
    """'anchor' / 'anchor-1' / 'anchor-2' tokens in a role's model field."""

    def test_anchor_token_omits_model(self):
        """'anchor' → zero-step contract → model field omitted (inherit)."""
        block = {"coder": {"platform": "codex", "model": "anchor"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="opus", family="anthropic")
        assert "model" not in resolved["coder"]

    def test_anchor_minus1_returns_one_rung_below(self):
        """anchor-1 with anchor=opus (index 2) → sonnet (index 1)."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="opus", family="anthropic")
        assert resolved["coder"]["model"] == km.ID_MAP["sonnet"]

    def test_anchor_minus1_at_floor_omits_model(self):
        """anchor-1 with anchor=haiku (floor, index 0) → clamped to anchor_idx → inherit."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="haiku", family="anthropic")
        assert "model" not in resolved["coder"]

    def test_anchor_minus2_opus_returns_haiku(self):
        """anchor-2 with anchor=opus (index 2) → max(0, 0) = 0 → haiku."""
        block = {"coder": {"platform": "codex", "model": "anchor-2"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="opus", family="anthropic")
        assert resolved["coder"]["model"] == km.ID_MAP["haiku"]

    def test_anchor_minus2_sonnet_returns_haiku(self):
        """anchor-2 with anchor=sonnet (index 1) → max(0, -1) = 0 → haiku."""
        block = {"coder": {"platform": "codex", "model": "anchor-2"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="sonnet", family="anthropic")
        assert resolved["coder"]["model"] == km.ID_MAP["haiku"]

    def test_anchor_minus2_at_floor_omits_model(self):
        """anchor-2 with anchor=haiku (floor, index 0) → max(0,-2)=0 == anchor_idx → inherit."""
        block = {"coder": {"platform": "codex", "model": "anchor-2"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="haiku", family="anthropic")
        assert "model" not in resolved["coder"]

    def test_unknown_anchor_omits_model(self):
        """Unknown anchor short-name → inherit-on-doubt → model omitted."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="unknown-model", family="anthropic")
        assert "model" not in resolved["coder"]

    def test_unknown_family_omits_model(self):
        """Unknown family key → inherit-on-doubt → model omitted."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="opus", family="unknown-family")
        assert "model" not in resolved["coder"]

    def test_absolute_model_id_passes_through(self):
        """Absolute model ID is never treated as a relative token — passes through unchanged (BC)."""
        block = {"coder": {"platform": "codex", "model": "claude-opus-4-8"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="sonnet", family="anthropic")
        assert resolved["coder"]["model"] == "claude-opus-4-8"

    def test_absent_model_field_bc(self):
        """Absent model field in assignment → no model in result (BC unchanged)."""
        block = {"coder": {"platform": "codex"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="sonnet", family="anthropic")
        assert "model" not in resolved["coder"]

    def test_no_anchor_family_relative_token_inherits(self):
        """No anchor/family kwargs supplied → relative token falls through to inherit; old call-sites unaffected."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX)
        assert "model" not in resolved["coder"]

    def test_anchor_minus1_fable_returns_opus(self):
        """anchor-1 with anchor=fable (index 3) → opus (index 2)."""
        block = {"coder": {"platform": "codex", "model": "anchor-1"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="fable", family="anthropic")
        assert resolved["coder"]["model"] == km.ID_MAP["opus"]

    def test_effort_preserved_alongside_relative_token(self):
        """effort field is retained regardless of relative model token resolution."""
        block = {"coder": {"platform": "codex", "model": "anchor-1", "effort": "low"}}
        resolved = kr.resolve_roles(block, _CONFIRMED_CODEX, anchor="opus", family="anthropic")
        assert resolved["coder"]["effort"] == "low"
        assert resolved["coder"]["model"] == km.ID_MAP["sonnet"]
