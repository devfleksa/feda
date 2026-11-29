"""Fixture table for the key algorithm: profile → expected ticket and open questions.
Catalog = the live seed (/tickets, /agenda, /meeting-slots, /campaigns of 2026-11-28)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from gc_agent.engine import Catalog, NeedsProfile, Observation, Tuning, recommend
from gc_agent.engine.profile import Fact
from gc_agent.engine.state import Commerce, QuoteRec, best_campaign_code

SEED = json.loads((Path(__file__).parent / "fixtures" / "seed_catalog.json").read_text())
NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
T = Tuning()


def catalog(**changes) -> Catalog:
    cat = Catalog.from_api(
        SEED["tickets"], SEED["agenda"], SEED["meeting_slots"], SEED["campaigns"], 1
    )
    for tier, available in changes.items():
        cat.tiers[tier].available = available
    return cat


def profile(
    roles=None, goals=(), budget=None, crm_budget=None, crm_role=None, **obs
) -> NeedsProfile:
    p = NeedsProfile()
    if crm_role:
        p.roles = Fact(value=[crm_role], source="crm", confidence=T.crm_prior_conf)
    if crm_budget is not None:
        p.budget = Fact(value=Decimal(str(crm_budget)), source="crm", confidence=T.crm_prior_conf)
    p.apply(Observation(roles=roles or [], goals=list(goals), budget_usd=budget, **obs), seq=1)
    return p


def founder_quote(final: str, code: str | None = "EARLY20") -> Commerce:
    c = Commerce()
    q = QuoteRec(
        quote_id="q1",
        tier_id="pass_founder",
        campaign_code=code,
        final_price=Decimal(final),
        eligible_campaigns=[{"code": "EARLY20", "discount_usd": 57.8}],
        business_version=1,
    )
    c.quotes[q.quote_id] = q
    return c


CASES = [
    # id, profile kwargs, commerce, catalog changes, expected tier, expected need, flags
    (
        "founder_all_known",
        dict(roles=["founder"], goals=["raise_funding"], budget=300),
        None,
        {},
        "pass_founder",
        [],
        {},
    ),
    (
        "founder_crm_only",
        dict(crm_role="founder", crm_budget=400),
        None,
        {},
        "pass_founder",
        ["role_confirm"],
        {},
    ),
    (
        "founder_budget_unknown",
        dict(roles=["founder"], goals=["ai_tech"]),
        None,
        {},
        "pass_founder",
        ["budget"],
        {},
    ),
    (
        "founder_low_budget_networking",
        dict(roles=["founder"], goals=["networking"], budget=200),
        None,
        {},
        "pass_community",
        [],
        {},
    ),
    (
        "founder_low_budget_investors_list_price",
        dict(roles=["founder"], goals=["raise_funding"], budget=200),
        None,
        {},
        "pass_community",
        [],
        {},
    ),
    (
        "founder_low_budget_investors_quote",
        dict(roles=["founder"], goals=["raise_funding"], budget=200),
        "231.20",
        {},
        "pass_founder",
        [],
        {},
    ),
    (
        "founder_customer_budget_near_line",
        dict(roles=["founder"], budget=240),
        "231.20",
        {},
        "pass_founder",
        [],
        {},
    ),
    (
        "founder_crm_budget_near_line",
        dict(roles=["founder"], crm_budget=240),
        "231.20",
        {},
        "pass_founder",
        ["budget"],
        {},
    ),
    (
        "founder_crm_budget_comfortable",
        dict(roles=["founder"], crm_budget=400),
        "231.20",
        {},
        "pass_founder",
        [],
        {},
    ),
    (
        "student_budget_irrelevant",
        dict(roles=["student"]),
        None,
        {},
        "pass_student",
        ["evidence"],
        {"needs_approval": True},
    ),
    (
        "operator_single_option",
        dict(roles=["operator"], goals=["raise_funding"]),
        None,
        {},
        "pass_community",
        [],
        {"goal_gaps": ["raise_funding"]},
    ),
    (
        "investor_budget_too_low_for_pass",
        dict(roles=["investor"], budget=300, evidence="angel"),
        None,
        {},
        "pass_community",
        [],
        {},
    ),
    (
        "investor_nothing_affordable",  # cheapest feasible = closest honest alternative
        dict(roles=["investor"], budget=100, evidence="angel"),
        None,
        {},
        "pass_community",
        [],
        {"over_budget": True},
    ),
    (
        "investor_budget_unknown",
        dict(roles=["investor"], goals=["deal_flow"]),
        None,
        {},
        "pass_investor",
        ["budget", "evidence"],
        {},
    ),
    (
        "student_founder_wants_investors",
        dict(roles=["student", "founder"], goals=["raise_funding"], budget=300),
        None,
        {},
        "pass_founder",
        [],
        {},
    ),
    (
        "student_founder_no_goals",
        dict(roles=["student", "founder"]),
        None,
        {},
        "pass_student",
        ["goals", "evidence"],
        {},
    ),
    (
        "founder_sold_out",
        dict(roles=["founder"], budget=500),
        None,
        {"pass_founder": 0},
        "pass_community",
        [],
        {},
    ),
    (
        "customer_picks_community",
        dict(roles=["founder"], requested_tier="pass_community"),
        None,
        {},
        "pass_community",
        [],
        {},
    ),
    (
        "price_insensitive_skips_budget",
        dict(roles=["founder"], price_sensitivity="low"),
        None,
        {},
        "pass_founder",
        [],
        {},
    ),
]


@pytest.mark.parametrize("cid,pk,quote,changes,tier,need,flags", CASES, ids=[c[0] for c in CASES])
def test_recommend_table(cid, pk, quote, changes, tier, need, flags):
    commerce = founder_quote(quote) if quote else Commerce()
    rec = recommend(profile(**pk), commerce, catalog(**changes), T, NOW)
    assert rec.tier_id == tier, rec.reasons
    assert rec.need == need
    assert rec.certain == (not [n for n in need if n != "evidence"])
    for k, v in flags.items():
        assert getattr(rec, k) == v


def test_no_role_asks_role():
    rec = recommend(NeedsProfile(), Commerce(), catalog(), T, NOW)
    assert rec.tier_id is None and rec.need == ["role"]


def test_rejected_eligibility_falls_back():
    c = Commerce(eligibility={"pass_investor": "rejected"})
    rec = recommend(profile(roles=["investor"]), c, catalog(), T, NOW)
    assert rec.tier_id == "pass_community"


def test_quote_price_is_reference_not_list_price():
    rec = recommend(
        profile(roles=["founder"], budget=240), founder_quote("231.20"), catalog(), T, NOW
    )
    founder = next(s for s in rec.scores if s.tier_id == "pass_founder")
    assert founder.price_source == "quote" and founder.ref_price == Decimal("231.20")


def test_customer_overrides_crm_role():
    p = profile(crm_role="founder")
    p.apply(Observation(roles=["investor"]), seq=2)
    assert p.role_set(T) == ["investor"] and p.role_confirmed


def test_deterministic():
    p = profile(roles=["student", "founder"], goals=["ai_tech", "networking"], budget=250)
    a = recommend(p, Commerce(), catalog(), T, NOW)
    b = recommend(p, Commerce(), catalog(), T, NOW)
    assert a.model_dump() == b.model_dump()


@pytest.mark.parametrize(
    "eligible,expected",
    [
        (
            [
                {"code": "EARLY20", "discount_usd": 57.8},
                {"code": "USFOUNDER40", "discount_usd": 40},
            ],
            "EARLY20",
        ),
        ([{"code": "USFOUNDER40", "discount_usd": 40}], "USFOUNDER40"),
        ([{"code": "EARLY20", "discount_usd": 0}], None),
        ([], None),
    ],
)
def test_best_campaign_code(eligible, expected):
    assert best_campaign_code(eligible) == expected


def test_tuning_override(tmp_path):
    f = tmp_path / "t.json"
    f.write_text(json.dumps({"crm_prior_conf": 0.4, "max_discovery_turns": {"voice": 7}}))
    t = Tuning.load(f)
    assert (
        t.crm_prior_conf == 0.4 and t.max_discovery("voice") == 7 and t.max_discovery("email") == 2
    )
    f.write_text(json.dumps({"nope": 1}))
    with pytest.raises(ValueError):
        Tuning.load(f)
