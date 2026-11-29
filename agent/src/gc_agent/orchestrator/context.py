"""Build the guard's ``GuardContext`` from engine state + live knowledge, so every
action is vetted against the same facts the engine decided on."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from gc_agent.engine import LeadState
from gc_agent.orchestrator.knowledge import Knowledge
from gc_agent.policy.context import (
    Approval,
    GuardContext,
    HoldInfo,
    LeadSnapshot,
    QuoteInfo,
    VoiceSession,
)

CHANNELS = ("voice", "whatsapp", "email")


def talk_language(state: LeadState, lead: dict, channel: str, recap: bool = False) -> str:
    """Our customers are Turkish diaspora abroad: written summaries (every e-mail, and
    the recap after a call) carry the main language plus a short part in the other
    one. sc_08 checks the agent used both languages, and run v0.3's persona never
    switched (``also_speaks: [tr-TR]``), so this cannot depend on the persona.
    Chat and voice replies follow the customer's latest language."""
    lang = language_of(state)
    if lang == "mixed":
        return "mixed"
    if channel == "email" or (recap and channel != "voice"):
        return "bilingual" if lang == "tr" else "bilingual_en"
    return lang


def language_of(state: LeadState) -> str:
    lang = str(state.profile.language.value if state.profile.language else "tr").lower()
    if lang == "mixed":
        return "mixed"
    return "en" if lang.startswith("en") else "tr"


def guard_context(
    state: LeadState,
    k: Knowledge,
    now: datetime,
    *,
    voice: VoiceSession | None = None,
    recent: list[str] | None = None,
    pending_confirm: bool = False,
    extra_facts: dict | None = None,
) -> GuardContext:
    lid = state.lead_id
    perms = k.permissions(lid) or dict(state.convo.permissions)
    lead = {
        **k.leads.get(lid, {"id": lid}),
        "id": lid,
        "permissions": perms,
        "deal_stage": k.deal_stage(lid) or state.deal_stage,
        "version": k.version(lid),
    }
    snap = LeadSnapshot.from_api(lead, k.run_state_at)
    c, p = state.commerce, state.profile
    quotes = {
        q.quote_id: QuoteInfo(
            quote_id=q.quote_id,
            tier_id=q.tier_id,
            amounts=frozenset(x for x in (q.base_price, q.discount, q.final_price) if x),
            campaign_code=q.campaign_code,
            quantity=q.quantity,
            expires_at=q.expires_at,
            business_version=q.business_version,
        )
        for q in c.quotes.values()
    }
    holds = (
        {c.hold.hold_id: HoldInfo(c.hold.hold_id, c.hold.quote_id, c.hold.expires_at, True)}
        if c.hold
        else {}
    )
    approvals = (
        {c.accepted_quote_id: Approval(c.accepted_quote_id, "inbound_classifier")}
        if c.accepted_quote_id
        else {}
    )
    suppressed = (
        {"all"}
        if state.convo.opted_out_all
        else {ch for ch in CHANNELS if state.convo.permissions.get(ch) is False}
    )
    roles = list(p.roles.value) if p.roles else []  # CRM prior until the customer confirms
    facts: dict = {"roles": roles, "role_confirmed": p.role_confirmed}
    goals = p.goal_list() + p.goals_other
    if goals:
        facts["goals"] = goals
    if p.evidence:
        facts["evidence"] = str(p.evidence.value)
    if roles:
        facts["segment"] = roles[0]
    if p.budget and p.budget.source == "customer":
        facts["budget_usd"] = str(Decimal(str(p.budget.value)))
        facts["stated_amounts"] = [str(p.budget.value)]
    if p.requested():
        facts["requested_tier"] = p.requested()
    if state.crm_booked_without_order:
        facts["crm_booked_without_order"] = True
    facts.update(extra_facts or {})
    return GuardContext(
        lead=snap,
        now=now,
        tickets=k.tickets,
        campaigns=k.campaigns,
        quotes=quotes,
        holds=holds,
        approvals=approvals,
        order_id=c.order.order_id if c.order else None,
        order_tier=c.order.tier_id if c.order else None,
        order_state=c.order.state if c.order else None,
        pending_confirm=pending_confirm,
        eligibility=dict(c.eligibility),
        meeting_slots=k.slots,
        suppressed=suppressed,
        facts=facts,
        voice=voice,
        unanswered_outbound=state.convo.touches,
        business_version=k.business_version,
        last_offered_quote_id=c.presented_quote_id,
        grounding=k.fact_sheet,
        recent_turns=list(recent or []),
        language=language_of(state),
    )
