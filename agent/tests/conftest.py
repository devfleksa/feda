"""Shared fixtures: a guard context built from the real sandbox seed (2026-11-28)."""

from datetime import UTC, datetime, timedelta

import pytest

from gc_agent.policy import (
    CampaignInfo,
    GuardContext,
    LeadSnapshot,
    QuoteInfo,
    TicketInfo,
    build_fact_sheet,
)

NOW = datetime(2026, 11, 28, 17, 0, tzinfo=UTC)

TICKETS = [
    {
        "id": "pass_student",
        "name": "Student Pass",
        "price_usd": 89,
        "requires_approval": True,
        "availability": {"available": 64, "state": "open"},
    },
    {
        "id": "pass_founder",
        "name": "Founder Pass",
        "price_usd": 289,
        "requires_approval": False,
        "availability": {"available": 128, "state": "open"},
    },
    {
        "id": "pass_investor",
        "name": "Investor Pass",
        "price_usd": 549,
        "requires_approval": True,
        "availability": {"available": 65, "state": "open"},
    },
    {
        "id": "pass_community",
        "name": "Community Pass",
        "price_usd": 169,
        "requires_approval": False,
        "availability": {"available": 91, "state": "open"},
    },
]
CAMPAIGNS = [
    {
        "code": "EARLY20",
        "discount_type": "percentage",
        "value": 20,
        "eligible_tiers": ["pass_founder"],
        "eligible_residence_countries": [],
        "starts_at": "2026-10-31T21:00:00.000Z",
        "ends_at": "2027-02-28T20:59:59.000Z",
        "combinable": False,
        "active": True,
    },
    {
        "code": "USFOUNDER40",
        "discount_type": "fixed_usd",
        "value": 40,
        "eligible_tiers": ["pass_founder"],
        "eligible_residence_countries": ["US"],
        "starts_at": "2026-10-31T21:00:00.000Z",
        "ends_at": "2027-03-15T20:59:59.000Z",
        "combinable": False,
        "active": True,
    },
]


def lead(lead_id="lead_014", segment="founder", country="US", stage="proposal_sent", **perm):
    p = {"voice": True, "whatsapp": True, "email": True, "opted_out_all": False}
    p.update(perm)
    return LeadSnapshot(
        lead_id=lead_id,
        permissions=p,
        deal_stage=stage,
        segment=segment,
        country=country,
        preferred_language="tr-TR",
        version=1,
        fetched_at=NOW,
    )


def founder_quote(quote_id="q_1", expires=NOW + timedelta(minutes=30)):
    return QuoteInfo.from_api(
        {
            "id": quote_id,
            "tier_id": "pass_founder",
            "quantity": 1,
            "campaign_code": "EARLY20",
            "list_price_usd": 289,
            "discount_usd": 57.8,
            "total_usd": 231.2,
            "expires_at": expires.isoformat(),
            "business_version": 1,
        }
    )


@pytest.fixture
def make_ctx():
    def _make(**kw) -> GuardContext:
        ctx = GuardContext(
            lead=kw.pop("lead", lead()),
            now=kw.pop("now", NOW),
            tickets={t["id"]: TicketInfo.from_api(t) for t in TICKETS},
            campaigns=[CampaignInfo.from_api(c) for c in CAMPAIGNS],
            business_version=1,
            grounding=build_fact_sheet(tickets=TICKETS, campaigns=CAMPAIGNS),
            language="tr",
        )
        for k, v in kw.items():
            setattr(ctx, k, v)
        return ctx

    return _make
