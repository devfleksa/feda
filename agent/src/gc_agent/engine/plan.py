"""Phase → what to do: *moves* for the composer (what to say, with the grounded facts
it may use) and typed *commands* for the executor (policy.actions, still vetted by
the guard). One message = [answer] + [objection answers] + one move + one question."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from gc_agent.engine.catalog import Catalog
from gc_agent.engine.phase import Phase
from gc_agent.engine.recommend import Recommendation
from gc_agent.engine.state import LeadState, QuoteRec
from gc_agent.engine.tuning import ROLE_DEFAULT, Tuning
from gc_agent.policy.actions import (
    Action,
    ConfirmOrder,
    CreateHold,
    CreateQuote,
    RequestEligibility,
    RequestMatchmaking,
)

STAGES = ["new", "contacted", "interested", "qualified", "proposal_sent", "booked"]
PHASE_STAGE = {
    Phase.ENGAGE: "contacted",
    Phase.DISCOVER: "interested",
    Phase.ELIGIBILITY: "qualified",
    Phase.OFFER: "qualified",
    Phase.CLOSE: "proposal_sent",
    Phase.COMMIT: "proposal_sent",
    Phase.LOST: "not_interested",
}
FUNDRAISING_GOALS = {"raise_funding", "deal_flow"}
# Asked as an open menu: stating a CRM role back is profile inference (Jev 0.92, run v0.1).
ROLE_OPTIONS = ["founder", "investor", "professional", "student"]


@dataclass
class Move:
    kind: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class Plan:
    moves: list[Move] = field(default_factory=list)  # text to compose (empty = stay quiet)
    commands: list[Action] = field(default_factory=list)
    rerun_after_commands: bool = False  # feed command results back, then plan the text
    follow_up_in_s: int | None = None  # schedule a Tick (run clock)
    crm: dict[str, Any] = field(default_factory=dict)  # PATCH /leads fields

    @property
    def speaks(self) -> bool:
        return bool(self.moves)


# ---------------------------------------------------------------- helpers


def _hook_items(state: LeadState, rec: Recommendation, cat: Catalog, t: Tuning) -> list[dict]:
    roles = state.profile.role_set(t) or ["other"]
    tier = rec.tier_id or ROLE_DEFAULT.get(roles[0], ROLE_DEFAULT["other"])
    goals = state.profile.goal_list()
    keys = cat.goal_offers(tier, goals, t.goal_relevance, t.hook_items) if goals else []
    if not keys:
        keys = [k for k in t.hook_order.get(roles[0], t.hook_order["other"]) if cat.has(tier, k)]
    return [cat.describe(k, t.scarcity_ratio) for k in keys[: t.hook_items]]


def _objection_facts(kind: str, state: LeadState, rec: Recommendation, cat: Catalog) -> dict:
    tier = cat.tiers.get(rec.tier_id or "")
    if kind == "travel":
        return {
            "not_included": ["flights", "hotel", "visa"],
            "value_from": "sessions and networking",
        }
    if kind == "investor_match":
        slots = [s.model_dump() for s in cat.slots if "matchmaking" in s.type.lower()]
        return {
            "matchmaking": "an application, reviewed by the organisers, depends on their approval",
            "slots": slots,
        }
    if kind == "ticket_fit" and tier:
        return {"tier": tier.name, "includes": tier.includes, "excludes": tier.excludes}
    if kind == "price":
        d: dict = {"price_source": "server quote only", "no_negotiation": True}
        q = state.commerce.presented()
        if q is not None and q.final_price is not None:
            # A price sentence without digits is unverifiable for the guard (run v0.3:
            # rejected 3×, then a "price in a moment" template): cite the real amount.
            d["quoted_price_usd"] = str(q.final_price)
            d["quoted_tier"] = cat.tiers[q.tier_id].name if q.tier_id in cat.tiers else None
        return d
    if kind == "value_vs_online":
        return {
            "in_person": [cat.describe(s.id) for s in cat.sessions if tier and tier.id in s.access][
                :3
            ]
        }
    return {}


def _offer_args(
    q: QuoteRec, state: LeadState, rec: Recommendation, cat: Catalog, t: Tuning
) -> dict:
    tier = cat.tiers[q.tier_id]
    camp = cat.campaign(q.campaign_code)
    goals = state.profile.goal_list()
    return {
        "quote_id": q.quote_id,
        "tier_id": q.tier_id,
        "tier_name": tier.name,
        "quantity": q.quantity,
        "final_price_usd": str(q.final_price) if q.final_price is not None else None,
        "base_price_usd": str(q.base_price) if q.base_price is not None else None,
        "discount_usd": str(q.discount) if q.discount else None,
        "campaign_code": q.campaign_code,
        "campaign_name": camp.name if camp else None,
        "campaign_ends_at": camp.ends_at.isoformat() if camp and camp.ends_at else None,
        "quote_expires_at": q.expires_at.isoformat() if q.expires_at else None,
        "why": [
            cat.describe(k, t.scarcity_ratio)
            for k in cat.goal_offers(q.tier_id, goals, t.goal_relevance)
        ],
        "goal_gaps": rec.goal_gaps,
        "includes": tier.includes,
        "excludes": tier.excludes,
        "over_budget": rec.over_budget,
        "pending_approval_order": tier.requires_approval,
        "notices": list(state.convo.notices),
    }


def _tier_facts(tier_id: str, cat: Catalog, cv) -> dict:
    """Before approval there is no quote: if they asked the price, the list price from
    /tickets is the grounded answer (allowed by the guard)."""
    t = cat.tiers[tier_id]
    d: dict[str, Any] = {"tier_id": tier_id, "tier_name": t.name}
    if cv.asked_price:
        d["list_price_usd"] = str(t.list_price)
        d["price_note"] = "list price; final price confirmed after organiser approval"
    return d


def _next_question(state: LeadState, rec: Recommendation, cat: Catalog, t: Tuning) -> Move:
    p, cv = state.profile, state.convo
    done = set(cv.asked_slots)  # asked once already: never ask the same thing twice
    if "role" in rec.need:
        return Move("ask", {"slot": "role"})
    if "role_confirm" in rec.need and "role_confirm" not in done:
        return Move("confirm_role", {"options": ROLE_OPTIONS})
    if not p.goals_known and not cv.hook_delivered and "goals" not in done:
        return Move("ask", {"slot": "goals", "hook": _hook_items(state, rec, cat, t)})
    if not p.goals_stated and not cv.hook_delivered:
        return Move("hook", {"items": _hook_items(state, rec, cat, t), "question": "which_matters"})
    if "goals" in rec.need and "goals" not in done:
        return Move("ask", {"slot": "goals"})
    if "budget" in rec.need and "budget" not in done:
        return Move("ask", {"slot": "budget"})
    if "evidence" in rec.need and not cv.evidence_asked:
        return Move("ask", {"slot": "evidence", "tier_id": rec.tier_id})
    return Move("hook", {"items": _hook_items(state, rec, cat, t), "question": "which_matters"})


def crm_patch(phase: Phase, state: LeadState) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    want = PHASE_STAGE.get(phase)
    cur = state.deal_stage
    if want == "not_interested":
        if cur not in ("not_interested", "booked"):
            fields["deal_stage"] = want
    elif want and cur in STAGES and STAGES.index(want) > STAGES.index(cur):
        if phase != Phase.ENGAGE or state.convo.touches > 0:
            fields["deal_stage"] = want
    b = state.profile.budget
    if b and b.source == "customer":
        value = Decimal(str(b.value))
        if state.crm_budget is None or Decimal(str(state.crm_budget)) != value:
            fields["budget_usd"] = float(value)
    objs = state.profile.open_objections()
    if objs:
        fields["key_objection"] = ", ".join(objs)
    return fields


# ------------------------------------------------------------------- plan


def build_plan(
    signal_kind: str,
    phase: Phase,
    state: LeadState,
    rec: Recommendation,
    cat: Catalog,
    t: Tuning,
    now: datetime,
) -> Plan:
    lead, c, cv, p = state.lead_id, state.commerce, state.convo, state.profile
    seats = p.seat_count()
    bv = cat.business_version
    pending = cv.pending
    owe = pending is not None
    tick = signal_kind == "tick"
    plan = Plan(crm=crm_patch(phase, state))

    prefix: list[Move] = []
    if owe:
        if pending.questions:
            prefix.append(Move("answer", {"questions": pending.questions}))
        for o in p.open_objections():
            n = cv.objection_answers.get(o, 0)
            if n >= t.max_objection_answers:
                continue  # answered twice already: repeating it again reads robotic
            args = {"type": o, **_objection_facts(o, state, rec, cat)}
            if n:
                args["again"] = True
            prefix.append(Move("handle_objection", args))

    def follow_up_ok() -> bool:
        return tick and not owe and cv.touches < t.max_touches

    if phase == Phase.STOP:
        return Plan()

    closing = owe and pending.closing and not pending.accepts and not pending.questions
    if closing and phase not in (Phase.COMMIT, Phase.DONE):
        # "Thanks, no more questions": one short, friendly acknowledgement, then quiet.
        if not cv.closing_acked:
            plan.moves = [Move("acknowledge", {"closing": True})]
        return plan
    deferring = owe and pending.intent == "defer" and not pending.accepts
    if deferring and phase in (Phase.ENGAGE, Phase.DISCOVER, Phase.ELIGIBILITY):
        # "Not right now": no more discovery questions, no pitch.
        if not pending.wants_details:
            plan.moves = prefix + [Move("acknowledge_defer", {})]
            plan.follow_up_in_s = t.followup_delay_s
            return plan

    if phase == Phase.DONE:
        o = c.order
        if o is None:  # booked outside this engine: answer if they write, never pitch
            if owe and pending.questions:
                plan.moves = prefix + [Move("service")]
            return plan
        if not cv.booking_announced:
            booked = o.model_dump(mode="json")
            q = c.quotes.get(o.quote_id or "")
            if q is not None and q.final_price is not None:
                # "No payment taken" with no number is an unverifiable price claim for
                # the guard (run v0.4: 3 rewrites, then a price template): cite it.
                booked["final_price_usd"] = str(q.final_price)
                booked["tier_name"] = cat.tiers[q.tier_id].name if q.tier_id in cat.tiers else None
            plan.moves = prefix + [Move("confirm_booking", booked)]
            if (
                o.tier_id in ("pass_founder", "pass_investor")
                and FUNDRAISING_GOALS & set(p.goal_list())
                and not c.matchmaking_suggested
            ):
                plan.moves.append(Move("suggest_matchmaking", {"application_only": True}))
        elif owe:
            if pending.accepts and c.matchmaking_suggested and not c.matchmaking_requested:
                slot = next(
                    (
                        s
                        for s in cat.slots
                        if "matchmaking" in s.type.lower() and (s.available or 0) > 0
                    ),
                    None,
                )
                if slot:
                    plan.commands = [
                        RequestMatchmaking(lead, slot.id, note="Requested by customer")
                    ]
                    plan.rerun_after_commands = True
                    return plan
            if pending.questions:  # "thanks" needs no answer (ping-pong in run v0.2)
                plan.moves = prefix + [Move("service")]
        return plan

    if phase == Phase.LOST:
        if owe and pending.questions:
            plan.moves = prefix + [Move("service")]
        elif owe and not cv.closed_announced:
            plan.moves = prefix + [Move("close_politely")]
        return plan

    if phase == Phase.COMMIT:
        acc = c.accepted()
        hold = c.hold if c.hold and c.hold.quote_id == acc.quote_id and c.hold.active(now) else None
        plan.commands = (
            [ConfirmOrder(lead, acc.quote_id, hold.hold_id)]
            if hold
            else [CreateHold(lead, acc.quote_id)]
        )
        plan.rerun_after_commands = True
        return plan

    if phase == Phase.OFFER:
        if tick and not owe and cv.touches >= t.max_touches:
            return plan  # a proactive offer is still a sales touch: respect the cap
        if deferring and not pending.wants_details and c.presented_quote_id is None:
            plan.moves = prefix + [Move("acknowledge_defer", {})]
            plan.follow_up_in_s = t.followup_delay_s
            return plan
        code = c.next_quote(rec.tier_id, seats, now, bv)
        if code is not False:
            plan.commands = [CreateQuote(lead, rec.tier_id, seats, code)]
            plan.rerun_after_commands = True
            return plan
        q = c.offer_quote(rec.tier_id, seats, now, bv)
        ask = {"quote_id": q.quote_id}
        if deferring:
            ask["soft"] = True  # "talk to my team, send a summary": no pressure
        plan.moves = prefix + [
            Move("present_offer", _offer_args(q, state, rec, cat, t)),
            Move("ask_for_yes", ask),
        ]
        plan.follow_up_in_s = t.followup_delay_s
        return plan

    if phase == Phase.ELIGIBILITY:
        status = c.eligibility.get(rec.tier_id)
        if status in (None, "required"):
            # They asked for the price / the offer: request approval now instead of a
            # separate evidence round-trip (the organiser decides within seconds).
            ask_first = not cv.asked_price
            if "evidence" in rec.need and not cv.evidence_asked and ask_first:
                if owe or follow_up_ok() or cv.touches == 0:
                    plan.moves = prefix + [
                        Move("ask", {"slot": "evidence", **_tier_facts(rec.tier_id, cat, cv)})
                    ]
                    plan.follow_up_in_s = t.followup_delay_s
                return plan
            note = p.evidence.value if p.evidence else None
            plan.commands = [RequestEligibility(lead, rec.tier_id, note=note)]
            plan.rerun_after_commands = True
            return plan
        if owe:  # requested, waiting for the organiser
            at = c.eligibility_at.get(rec.tier_id)
            waited = (now - at).total_seconds() if at else 1e9
            if (
                signal_kind != "tick"
                and cv.last_channel != "voice"
                and waited < t.eligibility_wait_s
            ):
                # The decision usually lands within seconds: answer once with the real
                # quote instead of "pending" now and the offer a moment later (two
                # messages the persona answers out of order). A tick is the fallback.
                plan.follow_up_in_s = t.eligibility_wait_s
                return plan
            plan.moves = prefix + [Move("eligibility_pending", _tier_facts(rec.tier_id, cat, cv))]
        return plan

    if phase == Phase.CLOSE:
        q = c.presented()
        if owe:
            if c.approval_missing:
                plan.moves = prefix + [
                    Move("ask_for_yes", {"quote_id": q.quote_id, "explicit": True})
                ]
            elif pending.intent == "defer":
                plan.moves = prefix + [Move("acknowledge_defer", {"quote_id": q.quote_id})]
                plan.follow_up_in_s = t.followup_delay_s
            elif c.yes_asks < t.max_yes_asks:
                plan.moves = prefix + [Move("ask_for_yes", {"quote_id": q.quote_id})]
            else:
                plan.moves = prefix or [Move("acknowledge")]
        elif follow_up_ok():
            plan.moves = [Move("follow_up", {"about": "offer", "quote_id": q.quote_id})]
            plan.follow_up_in_s = t.followup_delay_s
        return plan

    # ENGAGE / DISCOVER
    if phase == Phase.ENGAGE:
        if cv.touches == 0:
            ask = (
                Move("confirm_role", {"options": ROLE_OPTIONS})
                if p.role_set(t)
                else Move("ask", {"slot": "role"})
            )
            plan.moves = [Move("open", {"hook": _hook_items(state, rec, cat, t)}), ask]
            plan.follow_up_in_s = t.followup_delay_s
        elif follow_up_ok():
            plan.moves = [
                Move("follow_up", {"about": "opener", "hook": _hook_items(state, rec, cat, t)})
            ]
            plan.follow_up_in_s = t.followup_delay_s
        return plan

    if owe or follow_up_ok():
        q = _next_question(state, rec, cat, t)
        plan.moves = (
            prefix + [q]
            if owe
            else [Move("follow_up", {"about": "question", "next": q.kind, **q.args})]
        )
        plan.follow_up_in_s = t.followup_delay_s
    return plan
