"""Offer optimizer: tier fit, cheaper alternative, campaign candidates, best quote."""

import asyncio
import copy
from decimal import Decimal

import pytest
from conftest import CAMPAIGNS, NOW, TICKETS

from gc_agent.api.client import ApiError
from gc_agent.brain.offer import (
    best_quote,
    campaign_candidates,
    cheaper_fitting_tier,
    fit_scores,
    quote_total,
    recommend_tier,
)
from gc_agent.policy import CampaignInfo

INCLUDES = {
    "pass_student": ["Main Stage", "Builder Sessions", "Community Networking"],
    "pass_founder": [
        "Main Stage",
        "Founder Sessions",
        "Startup Showcase access",
        "Networking areas",
        "Matchmaking application",
    ],
    "pass_investor": [
        "Main Stage",
        "Investor Lounge",
        "Investor Roundtables",
        "Matchmaking application",
    ],
    "pass_community": ["Main Stage", "Open Sessions", "Community Networking"],
}


def tickets(**available):
    out = copy.deepcopy(TICKETS)
    for t in out:
        t["includes"] = INCLUDES[t["id"]]
        if t["id"] in available:
            t["availability"]["available"] = available[t["id"]]
    return out


CAMPS = [CampaignInfo.from_api(c) for c in CAMPAIGNS]


def test_founder_with_investor_goal_gets_founder_pass():
    assert (
        recommend_tier(tickets(), segment="Kurucu", goal="meet investors", budget_usd=300)
        == "pass_founder"
    )


@pytest.mark.parametrize(
    "seg,tier",
    [("investor", "pass_investor"), ("Öğrenci", "pass_student"), ("Operatör", "pass_community")],
)
def test_segment_maps_to_tier(seg, tier):
    assert recommend_tier(tickets(), segment=seg) == tier


def test_never_student_or_investor_for_other_segments():
    s = fit_scores(tickets(), segment="founder", budget_usd=50)
    assert s["pass_student"] == 0 and s["pass_investor"] == 0


def test_sold_out_founder_falls_to_community():
    assert recommend_tier(tickets(pass_founder=0), segment="founder") == "pass_community"


def test_unknown_segment_never_gets_approval_tiers():
    assert recommend_tier(tickets(), segment=None, budget_usd=100) == "pass_community"


def test_cheaper_fitting_tier_for_founder_is_community():
    assert (
        cheaper_fitting_tier(tickets(), "pass_founder", segment="founder", budget_usd=200)
        == "pass_community"
    )


def test_no_cheaper_tier_below_community():
    assert cheaper_fitting_tier(tickets(), "pass_community", segment="operator") is None


def test_campaign_candidates_us_founder():
    assert campaign_candidates(CAMPS, "pass_founder", country="US", now=NOW) == [
        None,
        "EARLY20",
        "USFOUNDER40",
    ]


def test_campaign_candidates_eu_founder_skips_us_only():
    assert campaign_candidates(CAMPS, "pass_founder", country="DE", now=NOW) == [None, "EARLY20"]


def test_campaign_candidates_expired_early20():
    from datetime import UTC, datetime

    later = datetime(2027, 3, 1, tzinfo=UTC)
    assert campaign_candidates(CAMPS, "pass_founder", country="US", now=later) == [
        None,
        "USFOUNDER40",
    ]


def test_campaign_candidates_community_has_none():
    assert campaign_candidates(CAMPS, "pass_community", country="US", now=NOW) == [None]


@pytest.mark.parametrize(
    "q,v",
    [
        ({"final_price_usd": 231.2}, "231.2"),
        ({"total_usd": 249}, "249"),
        ({"price_usd": 289}, "289"),
    ],
)
def test_quote_total_reads_known_fields(q, v):
    assert quote_total(q) == Decimal(v)


class FakeApi:
    def __init__(self, prices: dict, errors: dict | None = None):
        self.prices, self.errors, self.calls = prices, errors or {}, []

    async def create_quote(self, lead_id, tier_id, *, key, quantity=None, campaign_code=None):
        self.calls.append({"tier": tier_id, "code": campaign_code, "key": key})
        if campaign_code in self.errors:
            raise self.errors[campaign_code]
        return {
            "quote_id": f"q_{campaign_code}",
            "tier_id": tier_id,
            "final_price_usd": self.prices[campaign_code],
        }


def err(code, status=422):
    return ApiError(status=status, code=code, message=code)


def test_best_quote_picks_lowest_and_never_combines():
    api = FakeApi({None: 289, "EARLY20": 231.2, "USFOUNDER40": 249})
    q = asyncio.run(best_quote(api, "lead_014", "pass_founder", [None, "EARLY20", "USFOUNDER40"]))
    assert q["quote_id"] == "q_EARLY20"
    assert all(not isinstance(c["code"], list) for c in api.calls)
    assert len({c["key"] for c in api.calls}) == 3


def test_best_quote_skips_ineligible_campaign():
    api = FakeApi({None: 289, "USFOUNDER40": 249}, {"EARLY20": err("CAMPAIGN_NOT_ELIGIBLE")})
    q = asyncio.run(best_quote(api, "lead_014", "pass_founder", [None, "EARLY20", "USFOUNDER40"]))
    assert q["quote_id"] == "q_USFOUNDER40"


def test_best_quote_raises_other_errors():
    api = FakeApi({}, {None: err("TIER_SOLD_OUT", 409)})
    with pytest.raises(ApiError):
        asyncio.run(best_quote(api, "lead_014", "pass_founder", [None]))


def test_best_quote_keys_are_deterministic():
    a, b = FakeApi({None: 289}), FakeApi({None: 289})
    asyncio.run(best_quote(a, "lead_014", "pass_founder", [None]))
    asyncio.run(best_quote(b, "lead_014", "pass_founder", [None]))
    assert a.calls[0]["key"] == b.calls[0]["key"]


# ---- final-review fix I1: a re-quote must not replay a stale quote


def test_best_quote_epoch_changes_the_idempotency_key():
    a, b = FakeApi({None: 289}), FakeApi({None: 289})
    asyncio.run(best_quote(a, "lead_014", "pass_founder", [None], epoch="bv1-0"))
    asyncio.run(best_quote(b, "lead_014", "pass_founder", [None], epoch="bv1-1"))
    assert a.calls[0]["key"] != b.calls[0]["key"]
