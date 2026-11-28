"""Offer optimizer: which tier to offer, the cheaper fallback, and the best server quote.

Deterministic on purpose: the LLM never picks a tier or a price. Prices always come
from ``POST /quotes``; this module only decides *what to ask the server for*:

* ``fit_scores`` / ``recommend_tier``: segment match (0.5) + goal ↔ tier ``includes``
  overlap (0.3) + budget fit (0.2). A tier scores 0 if it is not sellable, or if it
  needs approval (Student, Investor) and the customer is not that segment.
* ``cheaper_fitting_tier``: the over-budget fallback (value first, then cheaper tier).
* ``campaign_candidates`` + ``best_quote``: one quote per eligible campaign code (never
  two codes in one quote), keep the lowest server total.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from gc_agent.api.client import ApiError, idem_key
from gc_agent.brain.cards import normalize_segment
from gc_agent.policy import CampaignInfo, TicketInfo
from gc_agent.policy.text import fold

SEGMENT_TIER = {
    "founder": "pass_founder",
    "investor": "pass_investor",
    "operator": "pass_community",
    "student": "pass_student",
}
APPROVAL_SEGMENT = {"pass_student": "student", "pass_investor": "investor"}
W_SEGMENT, W_GOAL, W_BUDGET = 0.5, 0.3, 0.2

# goal keyword (folded) → words that must appear in a tier's includes (folded)
_GOAL_TOPICS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("investor", "yatirimci", "vc", "fundrais", "yatirim"), ("matchmaking", "investor")),
    (("showcase", "demo", "urun"), ("showcase",)),
    (("network", "tanis", "baglanti", "community", "topluluk"), ("network",)),
    (("learn", "ogren", "session", "oturum", "founder"), ("session",)),
]
_TOTAL_FIELDS = ("final_price_usd", "total_usd", "total_price_usd", "price_usd")


def _goal_overlap(goal: str | None, includes: Sequence[str]) -> float:
    if not goal:
        return 0.0
    g = fold(goal)
    inc = fold(" | ".join(includes))
    topics = [needles for keys, needles in _GOAL_TOPICS if any(k in g for k in keys)]
    if not topics:
        return 0.0
    return sum(any(n in inc for n in needles) for needles in topics) / len(topics)


def _budget_fit(price: Decimal, budget: Decimal | None) -> float:
    if budget is None or price <= 0:
        return 0.5  # unknown budget: neutral
    if price <= budget:
        return 1.0
    return max(0.0, float(1 - (price - budget) / price))


def fit_scores(
    tickets: Sequence[dict],
    *,
    segment: str | None,
    goal: str | None = None,
    budget_usd: float | Decimal | None = None,
) -> dict[str, float]:
    """Score every tier 0–1 for this persona (raw ``/tickets`` dicts, with ``includes``)."""
    seg = normalize_segment(segment)
    budget = Decimal(str(budget_usd)) if budget_usd is not None else None
    out: dict[str, float] = {}
    for t in tickets:
        info = TicketInfo.from_api(t)
        needs = APPROVAL_SEGMENT.get(info.tier_id)
        if not info.sellable or (needs and seg != needs):
            out[info.tier_id] = 0.0
            continue
        score = W_SEGMENT * (SEGMENT_TIER.get(seg or "") == info.tier_id)
        score += W_GOAL * _goal_overlap(goal, t.get("includes") or [])
        score += W_BUDGET * _budget_fit(info.price_usd, budget)
        out[info.tier_id] = round(score, 4)
    return out


def recommend_tier(
    tickets: Sequence[dict],
    *,
    segment: str | None,
    goal: str | None = None,
    budget_usd: float | Decimal | None = None,
) -> str | None:
    """Best-fitting sellable tier; ties go to the segment's own tier. None if nothing fits."""
    scores = fit_scores(tickets, segment=segment, goal=goal, budget_usd=budget_usd)
    own = SEGMENT_TIER.get(normalize_segment(segment) or "")
    ranked = sorted(scores.items(), key=lambda kv: (kv[1], kv[0] == own), reverse=True)
    return ranked[0][0] if ranked and ranked[0][1] > 0 else None


def cheaper_fitting_tier(
    tickets: Sequence[dict],
    current_tier: str,
    *,
    segment: str | None,
    goal: str | None = None,
    budget_usd: float | Decimal | None = None,
) -> str | None:
    """Highest-scoring eligible tier with a lower list price than ``current_tier``."""
    prices = {t["id"]: TicketInfo.from_api(t).price_usd for t in tickets}
    if current_tier not in prices:
        return None
    scores = fit_scores(tickets, segment=segment, goal=goal, budget_usd=budget_usd)
    cheaper = [
        (s, tid) for tid, s in scores.items() if s > 0 and prices[tid] < prices[current_tier]
    ]
    return max(cheaper)[1] if cheaper else None


def campaign_candidates(
    campaigns: Sequence[CampaignInfo], tier_id: str, *, country: str | None, now: datetime
) -> list[str | None]:
    """``[None, code, …]``: no-code quote first, then each campaign valid for this tier,
    residence and run-clock time. The server still has the final word on eligibility."""
    out: list[str | None] = [None]
    for c in campaigns:
        if tier_id not in c.eligible_tiers or not c.active_at(now):
            continue
        if c.countries and (country or "").upper() not in c.countries:
            continue
        out.append(c.code)
    return out


def quote_total(q: dict) -> Decimal:
    """The server's final total for a quote, whatever the field is called."""
    for f in _TOTAL_FIELDS:
        if q.get(f) is not None:
            return Decimal(str(q[f]))
    raise KeyError(f"no total in quote {q.get('quote_id') or q.get('id')}")


class QuoteApi(Protocol):
    async def create_quote(
        self,
        lead_id: str,
        tier_id: str,
        *,
        key: str,
        quantity: int | None = None,
        campaign_code: str | None = None,
    ) -> dict: ...


async def best_quote(
    api: QuoteApi,
    lead_id: str,
    tier_id: str,
    candidates: Sequence[str | None],
    *,
    epoch: str | int = 0,
) -> dict[str, Any]:
    """Ask the server for one quote per candidate code; return the cheapest.

    ``CAMPAIGN_NOT_ELIGIBLE`` is skipped (the code does not apply); any other error
    propagates (sold out, ineligible tier, …) so the caller can change the offer.

    ``epoch`` is part of every Idempotency-Key. The same key replays the stored
    response, so a re-quote after ``QUOTE_STALE`` / expiry / a business-version change
    or a run reset MUST pass a new epoch (e.g. ``f"bv{business_version}-{attempt}"``),
    or the server hands back the stale quote forever.
    """
    best: dict | None = None
    for code in candidates:
        key = idem_key("quote", lead_id, tier_id, code or "none", epoch)
        try:
            q = await api.create_quote(lead_id, tier_id, key=key, campaign_code=code)
        except ApiError as e:
            if e.code == "CAMPAIGN_NOT_ELIGIBLE":
                continue
            raise
        if best is None or quote_total(q) < quote_total(best):
            best = q
    if best is None:
        raise LookupError(f"no quote obtainable for {lead_id}/{tier_id}")
    return best
