"""The engine's one entry point: ``step(state, signal) → (state', plan)``.

Sense → update → recommend → phase → plan, all pure. The orchestrator turns raw
events and API results into signals, runs the plan's commands through the guard,
and feeds their results back in as new signals (the feedback loop)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from gc_agent.engine.catalog import Catalog
from gc_agent.engine.observation import Observation
from gc_agent.engine.phase import Phase, derive
from gc_agent.engine.plan import Plan, build_plan
from gc_agent.engine.recommend import Recommendation, recommend
from gc_agent.engine.state import Hold, LeadState, Order, QuoteRec
from gc_agent.engine.tuning import Tuning
from gc_agent.policy.context import parse_time

DISCOVERY_MOVES = {"ask", "confirm_role", "hook", "open"}


# ---------------------------------------------------------------- signals


class Inbound(BaseModel):
    kind: Literal["inbound"] = "inbound"
    channel: str
    obs: Observation
    ref: str | None = None


class Tick(BaseModel):
    kind: Literal["tick"] = "tick"
    reason: str = "follow_up"


class OptOut(BaseModel):
    kind: Literal["opt_out"] = "opt_out"
    scope: str = "all"  # all | voice | whatsapp | email


class QuoteCreated(BaseModel):
    kind: Literal["quote_created"] = "quote_created"
    quote: dict


class QuoteFailed(BaseModel):
    kind: Literal["quote_failed"] = "quote_failed"
    tier_id: str
    code: str  # API error code
    campaign_code: str | None = None


class EligibilityUpdate(BaseModel):
    kind: Literal["eligibility"] = "eligibility"
    tier_id: str
    status: Literal["requested", "approved", "rejected"]


class HoldCreated(BaseModel):
    kind: Literal["hold_created"] = "hold_created"
    hold: dict


class HoldFailed(BaseModel):
    kind: Literal["hold_failed"] = "hold_failed"
    code: str  # TIER_SOLD_OUT | QUOTE_STALE | HOLD_EXPIRED | …


class OrderConfirmed(BaseModel):
    kind: Literal["order_confirmed"] = "order_confirmed"
    order: dict


class ConfirmFailed(BaseModel):
    kind: Literal["confirm_failed"] = "confirm_failed"
    code: str  # GUEST_CONFIRMATION_MISSING | QUOTE_STALE | HOLD_EXPIRED | …


class MessageSent(BaseModel):
    """The composed text for ``moves`` went out (guard allowed, API accepted)."""

    kind: Literal["message_sent"] = "message_sent"
    channel: str
    moves: list[dict]  # [{kind, args}]


class CrmPatched(BaseModel):
    kind: Literal["crm_patched"] = "crm_patched"
    fields: dict


class MatchmakingRequested(BaseModel):
    kind: Literal["matchmaking_requested"] = "matchmaking_requested"
    slot_id: str


Signal = Annotated[
    Inbound
    | Tick
    | OptOut
    | QuoteCreated
    | QuoteFailed
    | EligibilityUpdate
    | HoldCreated
    | HoldFailed
    | OrderConfirmed
    | ConfirmFailed
    | MessageSent
    | CrmPatched
    | MatchmakingRequested,
    Field(discriminator="kind"),
]


@dataclass
class StepResult:
    state: LeadState
    rec: Recommendation
    phase: Phase
    reason: str
    plan: Plan
    trace: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- reducer


def _on_inbound(
    s: LeadState, sig: Inbound, tuning: Tuning, catalog: Catalog, now: datetime
) -> None:
    obs, cv, c = sig.obs, s.convo, s.commerce
    cv.ever_replied = True
    cv.touches = 0
    cv.last_channel = sig.channel
    s.profile.apply(obs, s.seq, sig.ref)
    # An earlier message we have not answered yet (the persona replied again while we
    # were still thinking): answer both in one message, never the stale one alone.
    cv.pending = merge_pending(cv.pending, obs)
    if obs.asks_price or obs.wants_details:
        cv.asked_price = True  # "send me the details / the offer" → show the offer
    if not obs.closing:
        cv.closing_acked = False
    if obs.intent == "decline":
        cv.declined, cv.reopened = True, False
    elif cv.declined and obs.intent in ("accept", "question", "info"):
        cv.reopened = True

    if not obs.accepts:
        return
    q = c.presented()
    if q is None or not q.fresh(now, catalog.business_version):
        cv.asked_price = True  # wants to buy, but no live quote yet → offer first
        return
    if obs.requested_tier and obs.requested_tier != q.tier_id:
        return  # a yes to a different ticket: re-recommend, do not book this one
    c.accepted_quote_id, c.approval_missing = q.quote_id, False


def merge_pending(old: Observation | None, new: Observation) -> Observation:
    """Fold an unanswered earlier observation into the newest one. The newest intent
    wins; questions and objections add up; a pending yes is kept."""
    if old is None:
        return new
    m = new.model_copy(deep=True)
    m.questions = list(dict.fromkeys([*old.questions, *new.questions]))
    m.objections = sorted({*old.objections, *new.objections})
    m.asks_price = old.asks_price or new.asks_price
    m.wants_details = old.wants_details or new.wants_details
    m.closing = old.closing and new.closing
    if old.accepts and not new.accepts and new.intent in ("other", "question", "info"):
        m.accepts, m.intent = True, "accept"
        m.requested_tier = new.requested_tier or old.requested_tier
    return m


def _reduce(s: LeadState, sig: Any, tuning: Tuning, catalog: Catalog, now: datetime) -> None:
    c, cv = s.commerce, s.convo
    k = sig.kind
    if k == "inbound":
        _on_inbound(s, sig, tuning, catalog, now)
    elif k == "opt_out":
        if sig.scope == "all":
            cv.opted_out_all = True
            cv.permissions["opted_out_all"] = True
        else:
            cv.permissions[sig.scope] = False  # the guard enforces per-channel consent
    elif k == "quote_created":
        q = QuoteRec.from_api(sig.quote, s.seq)
        c.quotes[q.quote_id] = q
    elif k == "quote_failed":
        if sig.code == "ELIGIBILITY_NOT_MET":
            c.eligibility.setdefault(sig.tier_id, "required")
        elif sig.code == "CAMPAIGN_NOT_ELIGIBLE" and sig.campaign_code:
            c.bad_codes.setdefault(sig.tier_id, []).append(sig.campaign_code)
        elif sig.code == "TIER_SOLD_OUT":
            c.sold_out.append(sig.tier_id)
            cv.notices.append(f"sold_out:{sig.tier_id}")
    elif k == "eligibility":
        c.eligibility[sig.tier_id] = sig.status
        if sig.status == "requested":
            c.eligibility_at[sig.tier_id] = now
        if sig.status == "rejected":
            cv.notices.append(f"eligibility_rejected:{sig.tier_id}")
    elif k == "hold_created":
        h = sig.hold
        c.hold = Hold(
            hold_id=h.get("hold_id") or h.get("id"),
            quote_id=h.get("quote_id") or c.accepted_quote_id,
            expires_at=parse_time(h.get("expires_at")),
        )
    elif k in ("hold_failed", "confirm_failed"):
        acc = c.accepted()
        if sig.code == "TIER_SOLD_OUT" and acc:
            c.sold_out.append(acc.tier_id)
            cv.notices.append(f"sold_out:{acc.tier_id}")
            c.forget_quote(acc.quote_id)
        elif sig.code in ("QUOTE_STALE", "HOLD_EXPIRED", "QUOTE_EXPIRED"):
            cv.notices.append("quote_refreshed")
            c.forget_quote(acc.quote_id if acc else None)  # price may change → new yes needed
        elif sig.code == "GUEST_CONFIRMATION_MISSING":
            c.accepted_quote_id, c.approval_missing = None, True
            cv.pending = cv.pending or Observation(intent="other")  # owe an explicit re-ask
    elif k == "order_confirmed":
        o = sig.order
        c.order = Order(
            order_id=o.get("order_id") or o.get("id"),
            quote_id=o.get("quote_id") or c.accepted_quote_id,
            tier_id=o.get("tier_id"),
            state=o.get("state", "confirmed_mock"),
        )
        s.deal_stage = "booked"
    elif k == "message_sent":
        _on_sent(s, sig)
    elif k == "crm_patched":
        if "deal_stage" in sig.fields:
            s.deal_stage = sig.fields["deal_stage"]
        if "budget_usd" in sig.fields:
            s.crm_budget = Decimal(str(sig.fields["budget_usd"]))
    elif k == "matchmaking_requested":
        c.matchmaking_requested = True


def _on_sent(s: LeadState, sig: MessageSent) -> None:
    c, cv = s.commerce, s.convo
    if cv.pending is None:
        cv.touches += 1  # proactive (follow-up / opener)
    cv.pending = None
    cv.last_channel = sig.channel
    kinds = [m.get("kind") for m in sig.moves]
    if DISCOVERY_MOVES & set(kinds):
        cv.discovery_turns += 1

    def asked(slot: str | None) -> None:
        if slot and slot not in cv.asked_slots:
            cv.asked_slots.append(slot)

    for m in sig.moves:
        kind, args = m.get("kind"), m.get("args") or {}
        if kind == "follow_up" and args.get("next"):  # a nudge that repeats a question
            kind = args["next"]
        if kind in ("open", "hook") or (kind == "ask" and args.get("hook")):
            cv.hook_delivered = True
        if kind == "confirm_role":
            asked("role_confirm")
        elif kind == "ask":
            asked(args.get("slot"))
            if args.get("slot") == "evidence":
                cv.evidence_asked = True
        elif kind == "handle_objection":
            t = args.get("type")
            s.profile.objections[t] = "addressed"
            cv.objection_answers[t] = cv.objection_answers.get(t, 0) + 1
        elif kind in ("acknowledge", "acknowledge_defer"):
            cv.closing_acked = True
        elif kind == "present_offer":
            c.presented_quote_id = args.get("quote_id")
            c.yes_asks, c.approval_missing = 0, False
            cv.notices = []
        elif kind == "ask_for_yes":
            c.yes_asks += 1
            c.approval_missing = False
        elif kind == "confirm_booking":
            cv.booking_announced = True
        elif kind == "close_politely":
            cv.closed_announced = cv.closing_acked = True
        elif kind == "suggest_matchmaking":
            c.matchmaking_suggested = True


# ------------------------------------------------------------------- step


def step(
    state: LeadState,
    signal: Any,
    catalog: Catalog,
    tuning: Tuning,
    now: datetime,
) -> StepResult:
    s = state.model_copy(deep=True)
    s.seq += 1
    _reduce(s, signal, tuning, catalog, now)
    channel = s.convo.last_channel or "whatsapp"
    rec = recommend(s.profile, s.commerce, catalog, tuning, now)
    phase, reason = derive(s, rec, catalog, tuning, now, channel)
    plan = (
        Plan()
        if signal.kind in ("message_sent", "crm_patched")
        else build_plan(signal.kind, phase, s, rec, catalog, tuning, now)
    )
    trace = {
        "seq": s.seq,
        "signal": signal.kind,
        "phase": phase.value,
        "reason": reason,
        "tier": rec.tier_id,
        "certain": rec.certain,
        "need": rec.need,
        "rec_reasons": rec.reasons,
        "moves": [m.kind for m in plan.moves],
        "commands": [getattr(a, "kind", type(a).__name__) for a in plan.commands],
    }
    return StepResult(s, rec, phase, reason, plan, trace)
