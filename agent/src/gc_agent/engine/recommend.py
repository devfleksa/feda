"""The key algorithm: needs profile × live catalog → the best ticket, and which
unknowns could still change that answer.

  1 ELIGIBLE    role → tiers they may buy (rejected eligibility drops out)
  2 AVAILABLE   live seats ≥ seats wanted (sold out drops out)
  3 AFFORDABLE  ref price (server quote if we have one, else list) ≤ budget × (1 + stretch)
  4 CHOOSE      customer's own pick > role default > best goal coverage (ties → cheaper);
                nothing affordable → the cheapest feasible tier, marked over budget
  5 CERTAIN?    could a plausible answer to an unknown slot change step 4?

Pure: no I/O, no LLM, deterministic for a given profile + catalog. ADR-0008."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from gc_agent.engine.catalog import Catalog
from gc_agent.engine.profile import NeedsProfile
from gc_agent.engine.state import Commerce
from gc_agent.engine.tuning import ROLE_DEFAULT, ROLE_TIERS, Tuning


class TierScore(BaseModel):
    tier_id: str
    eligible: bool
    available: bool
    ref_price: Decimal
    price_source: Literal["quote", "list"]
    coverage: float
    is_default: bool
    stretch: float = 0.0
    affordable: bool | None = None  # None = budget unknown
    score: float = 0.0


class Recommendation(BaseModel):
    tier_id: str | None
    certain: bool  # no unknown left that could change tier_id
    need: list[str] = Field(default_factory=list)  # slots to ask, most valuable first
    reasons: list[str] = Field(default_factory=list)
    over_budget: bool = False
    needs_approval: bool = False
    goal_gaps: list[str] = Field(default_factory=list)  # their goals this tier does not serve
    ref_price: Decimal | None = None
    scores: list[TierScore] = Field(default_factory=list)


def _ordered_union(groups: list[tuple[str, ...]]) -> list[str]:
    out: list[str] = []
    for g in groups:
        out += [t for t in g if t not in out]
    return out


def recommend(
    profile: NeedsProfile,
    commerce: Commerce,
    catalog: Catalog,
    tuning: Tuning,
    now: datetime,
) -> Recommendation:
    roles = profile.role_set(tuning)
    if not roles:
        return Recommendation(tier_id=None, certain=False, need=["role"], reasons=["role unknown"])

    seats = profile.seat_count()
    goals = profile.goal_list()
    bv = catalog.business_version
    eligible = _ordered_union([ROLE_TIERS.get(r, ROLE_TIERS["other"]) for r in roles])
    defaults = {ROLE_DEFAULT.get(r, ROLE_DEFAULT["other"]) for r in roles}
    rejected = {t for t, s in commerce.eligibility.items() if s == "rejected"}
    budget = profile.budget_usd(tuning)

    rows: list[TierScore] = []
    for tid, tier in catalog.tiers.items():
        q = commerce.offer_quote(tid, seats, now, bv)
        if q is not None and q.final_price is not None:
            ref, src = q.final_price, "quote"
        else:
            ref, src = tier.list_price * seats, "list"
        rows.append(
            TierScore(
                tier_id=tid,
                eligible=tid in eligible and tid not in rejected,
                available=catalog.sellable(tid, seats) and tid not in commerce.sold_out,
                ref_price=ref,
                price_source=src,
                coverage=round(catalog.coverage(tid, goals, tuning.goal_relevance), 4),
                is_default=tid in defaults,
            )
        )
    rows.sort(key=lambda r: (r.ref_price, r.tier_id))
    feasible = [r for r in rows if r.eligible and r.available]
    if not feasible:
        return Recommendation(
            tier_id=None,
            certain=True,
            reasons=["no feasible tier (eligibility, sold out or rejected)"],
            scores=rows,
        )

    # Step 3: affordability, with a bigger stretch when the cheaper tiers miss the goal.
    for r in feasible:
        cheaper = [x for x in feasible if x.ref_price < r.ref_price]
        serves = bool(goals) and r.coverage >= tuning.goal_miss
        misses = serves and all(x.coverage < tuning.goal_miss for x in cheaper)
        r.stretch = tuning.stretch_high if misses else tuning.stretch_low
        if budget is not None:
            r.affordable = r.ref_price <= budget * (1 + Decimal(str(r.stretch)))
        r.score = tuning.w_default * r.is_default + tuning.w_goal * r.coverage

    # Step 4: choose.
    reasons: list[str] = []
    over = False
    asked = profile.requested()
    pick = next((r for r in feasible if r.tier_id == asked), None) if asked else None
    rb, rt = profile.budget, profile.requested_tier
    if (
        pick
        and pick.affordable is False
        and rb is not None
        and rt is not None
        and rb.source == "customer"
        and rb.seq > rt.seq
    ):
        # "I want X" and later "X is above my budget": the newer word wins.
        reasons.append(f"{pick.tier_id} was asked for, but a later budget rules it out")
        pick = None
    if pick:
        reasons.append(f"customer asked for {pick.tier_id}")
    else:
        pool = [r for r in feasible if r.affordable is not False]
        if not pool:
            # Nothing fits: the cheapest feasible tier is the closest honest alternative
            # (run v0.3: a $100 founder kept hearing the $231.20 Founder Pass).
            over = True
            cheapest = min(r.ref_price for r in feasible)
            pool = [r for r in feasible if r.ref_price == cheapest]
            reasons.append("no feasible tier within budget; cheapest feasible shown honestly")
        pick = sorted(pool, key=lambda r: (-r.score, r.ref_price, r.tier_id))[0]
        if pick.is_default:
            reasons.append(f"{pick.tier_id} fits stated role {'/'.join(roles)}")
        if goals:
            reasons.append(f"goal coverage {pick.coverage:.2f} for {', '.join(goals)}")
        if budget is not None and not over:
            reasons.append(f"within budget {budget} (stretch {pick.stretch:.0%})")

    # Step 5: which unknowns could still change the pick?
    need: list[str] = []
    if not profile.role_confirmed:
        need.append("role_confirm")
    feasible_defaults = [r for r in feasible if r.is_default]
    if len(feasible_defaults) > 1 and not profile.goals_known:
        need.append("goals")
    sens = profile.price_sensitivity.value if profile.price_sensitivity else None
    if not asked and sens != "low":
        cheaper_alt = any(x.ref_price < pick.ref_price for x in feasible)
        if budget is None:
            if cheaper_alt:
                need.append("budget")
        elif profile.budget and profile.budget.source != "customer":
            if (
                abs(budget - pick.ref_price)
                <= Decimal(str(tuning.budget_near_band)) * pick.ref_price
            ):
                need.append("budget")  # a prior close to the line: close to decisive
    certain = not need
    tier = catalog.tiers[pick.tier_id]
    if (
        tier.requires_approval
        and tuning.require_evidence
        and profile.evidence is None
        and commerce.eligibility.get(pick.tier_id) not in ("requested", "approved")
    ):
        need.append("evidence")

    return Recommendation(
        tier_id=pick.tier_id,
        certain=certain,
        need=need,
        reasons=reasons,
        over_budget=over,
        needs_approval=tier.requires_approval,
        goal_gaps=[
            g
            for g in goals
            if catalog.goal_score(pick.tier_id, g, tuning.goal_relevance) < tuning.goal_miss
        ],
        ref_price=pick.ref_price,
        scores=rows,
    )
