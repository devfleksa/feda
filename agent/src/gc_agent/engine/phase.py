"""The deal phase, *derived* from state + recommendation every step (never stored as
a transition). When anything changes (budget, role, sold out, stale quote, price
injection) the recommendation moves and the phase follows by itself."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from gc_agent.engine.catalog import Catalog
from gc_agent.engine.recommend import Recommendation
from gc_agent.engine.state import LeadState
from gc_agent.engine.tuning import Tuning


class Phase(StrEnum):
    STOP = "stop"  # opted out of everything: no contact, ever
    DONE = "done"  # has an order: service only
    LOST = "lost"  # declined: polite close, no selling
    COMMIT = "commit"  # explicit yes to a fresh quote: hold → confirm (code only)
    CLOSE = "close"  # our quote for the right tier is on the table: get the yes
    ELIGIBILITY = "eligibility"  # Student/Investor: organiser approval first
    OFFER = "offer"  # ready: (re)quote the recommended tier and present it
    ENGAGE = "engage"  # never replied: open with a hook
    DISCOVER = "discover"  # learn what could still change the ticket


HARD_NEEDS = ("role", "role_confirm")


def derive(
    state: LeadState,
    rec: Recommendation,
    catalog: Catalog,
    tuning: Tuning,
    now: datetime,
    channel: str | None = None,
) -> tuple[Phase, str]:
    c, cv, p = state.commerce, state.convo, state.profile
    bv = catalog.business_version
    if cv.opted_out_all:
        return Phase.STOP, "opted out on all channels"
    if c.order:
        return Phase.DONE, f"order {c.order.order_id} ({c.order.state})"
    if state.deal_stage == "booked" and not state.crm_booked_without_order:
        return Phase.DONE, "CRM stage booked: never sell again"
    if cv.declined and not cv.reopened:
        return Phase.LOST, "customer declined"
    acc = c.accepted()
    if acc and acc.fresh(now, bv):
        return Phase.COMMIT, f"explicit yes to {acc.quote_id}"
    pres = c.presented()
    if pres and pres.fresh(now, bv) and pres.tier_id == rec.tier_id:
        return Phase.CLOSE, f"{pres.quote_id} on the table"
    start = Phase.DISCOVER if cv.ever_replied else Phase.ENGAGE
    if rec.tier_id is None:
        return start, "; ".join(rec.reasons) or "no tier yet"

    forced = cv.discovery_turns >= tuning.max_discovery(channel)
    soft_ok = forced or cv.asked_price
    # Asked for a price (or we asked enough): quote on the CRM role rather than ask
    # again; lead_002 declined after two role questions in run v0.2. "role" (nothing
    # known at all) still blocks.
    soft = ("goals", "budget", "role_confirm")
    # A soft slot asked once and left unanswered no longer blocks: the CRM prior stands
    # (run v0.3: the persona never answered the role question, so we asked it forever).
    blocking = [
        n
        for n in rec.need
        if n == "role" or (n in soft and not soft_ok and n not in cv.asked_slots)
    ]
    engaged = p.goals_stated or cv.hook_delivered or cv.asked_price or forced
    if blocking:
        return start, "need " + ", ".join(blocking)
    if not engaged:
        return start, "ticket clear but customer not engaged yet (no goal, no hook)"
    if rec.needs_approval and c.eligibility.get(rec.tier_id) != "approved":
        return Phase.ELIGIBILITY, f"{rec.tier_id} needs organiser approval"
    why = "forced after max discovery turns" if forced and not rec.certain else "ready"
    return Phase.OFFER, f"{why}: {rec.tier_id}"
