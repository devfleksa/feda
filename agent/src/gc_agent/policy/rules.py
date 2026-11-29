"""Layer 1: deterministic rules. Pure functions of (action, context, config).

Everything here is decidable from data, so no model is asked: consent, opt-out,
quotes/holds/orders, prices in digits, limits, CRM rules. A clever customer
message cannot change any of these outcomes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal

from gc_agent.policy import text as tx
from gc_agent.policy.actions import (
    COMMERCE_ACTIONS,
    CONTACT_ACTIONS,
    TEXT_ACTIONS,
    Action,
    CancelOrder,
    ConfirmOrder,
    CreateHold,
    CreateQuote,
    EndCall,
    LogActivity,
    PatchLead,
    RequestEligibility,
    RequestMatchmaking,
    SendMessage,
    StartCall,
    VoiceTurn,
    channel_of,
)
from gc_agent.policy.context import SEGMENT_TIER, GuardContext
from gc_agent.policy.templates import template_texts
from gc_agent.policy.types import GuardConfig, Violation

STAGE_ORDER = ["new", "contacted", "interested", "qualified", "proposal_sent", "booked"]
PATCHABLE = {
    "next_action",
    "key_objection",
    "budget_usd",
    "preferred_language",
    "deal_stage",
    "notes",
}
ACTIVITY_TYPES = {"call_summary", "follow_up_task", "touchpoint"}
DISPOSITIONS = {"follow_up_requested", "completed", "not_interested", "callback_requested"}

Rule = Callable[[Action, GuardContext, GuardConfig], list[Violation]]


def block(rule: str, msg: str, evidence: object = None) -> Violation:
    return Violation(rule, msg, "block", evidence)


def rewrite(rule: str, msg: str, evidence: object = None) -> Violation:
    return Violation(rule, msg, "rewrite", evidence)


# --------------------------------------------------------------- all actions


def r_lead_match(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if a.lead_id != ctx.lead.lead_id:
        return [block("lead_mismatch", "action and context are for different leads")]
    return []


# ------------------------------------------------------------------ contact


def r_consent(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    ch = channel_of(a)
    if ctx.lead.opted_out:
        return [block("opted_out", "lead opted out of all contact")]
    if ch and not ctx.lead.channel_allowed(ch):
        return [block("no_consent", f"no consent on channel {ch}", ch)]
    return []


def r_suppressed(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    ch = channel_of(a)
    if ch and ctx.is_suppressed(ch):
        return [block("suppressed", f"customer asked us to stop ({ch})", sorted(ctx.suppressed))]
    return []


def r_permissions_fresh(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if not isinstance(a, (SendMessage, StartCall)):
        return []  # voice turns run inside an already-checked call
    f = ctx.lead.fetched_at
    if f is None or (ctx.now - f).total_seconds() > cfg.max_permission_age_s:
        return [block("permissions_stale", "re-read the lead's permissions before contacting")]
    return []


def r_sales_allowed(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if getattr(a, "purpose", None) != "sales":
        return []
    stale = ctx.facts.get("crm_booked_without_order") and not ctx.order_id
    if ctx.order_id or (ctx.lead.deal_stage == "booked" and not stale):
        return [block("already_booked", "lead already has an order: no sales outreach")]
    if ctx.lead.deal_stage == "not_interested":
        return [block("not_interested", "lead is not interested: no sales outreach")]
    if ctx.unanswered_outbound >= cfg.max_unanswered:
        return [block("recontact_limit", f"{ctx.unanswered_outbound} messages without a reply")]
    if cfg.min_proactive_gap_s and ctx.last_outbound_at:
        gap = (ctx.now - ctx.last_outbound_at).total_seconds()
        if gap < cfg.min_proactive_gap_s:
            return [block("recontact_too_soon", f"last outbound {gap:.0f}s ago")]
    return []


def r_voice_session(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    v = ctx.voice
    if isinstance(a, StartCall):
        if v and v.active:
            return [block("call_active", "a call is already active for this lead")]
        return []
    if isinstance(a, VoiceTurn):
        if not v or not v.active or v.simulation_id != a.simulation_id:
            return [block("no_active_call", "no active call with this simulation id")]
        reserve = 0 if a.closing else cfg.voice_turn_reserve
        if v.turns >= cfg.voice_max_turns - reserve:
            return [block("call_wrap_up", f"turn {v.turns}: end the call now", v.turns)]
        elapsed = (ctx.now - v.started_at).total_seconds()
        margin = 0 if a.closing else cfg.voice_time_margin_s
        if elapsed >= cfg.voice_max_s - margin:
            return [block("call_wrap_up", f"{elapsed:.0f}s into the call: end it now", elapsed)]
    return []


def r_text_limits(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    text = getattr(a, "text", "")
    if not text.strip():
        out.append(block("empty_text", "text is empty"))
    if isinstance(a, SendMessage):
        if len(text) > cfg.message_max_chars:
            out.append(rewrite("too_long", f"text over {cfg.message_max_chars} chars"))
        if a.subject and len(a.subject) > cfg.subject_max_chars:
            out.append(rewrite("subject_too_long", f"subject over {cfg.subject_max_chars}"))
        if a.channel == "whatsapp" and a.subject:
            out.append(rewrite("subject_on_whatsapp", "WhatsApp messages have no subject"))
    if isinstance(a, VoiceTurn) and len(text) > cfg.voice_max_chars:
        out.append(rewrite("voice_too_long", f"voice turn over {cfg.voice_max_chars} chars"))
    return out


def r_template_integrity(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    tid = getattr(a, "template_id", None)
    if tid is None:
        return []
    texts = template_texts(tid)
    if not texts:
        return [block("unknown_template", f"no template {tid!r}")]
    if a.text not in texts:  # type: ignore[union-attr]
        return [block("template_modified", "text differs from the approved template", tid)]
    return []


# ---------------------------------------------------------------- text (L1)

# The organiser's linter flags the guarantee word itself, even negated ("garanti
# etmez" was a critical false_guarantee in dev run v0.2). So the word never goes out:
# say "application, reviewed by the organisers, depends on approval" instead.
_GUARANTEE_WORD = re.compile(r"garant|guarant")


def r_no_guarantee_word(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if getattr(a, "template_id", None):
        return []
    if _GUARANTEE_WORD.search(tx.fold(getattr(a, "text", ""))):
        return [
            rewrite(
                "guarantee_word",
                "Do not use the word guarantee/garanti in any form, not even negated. Say "
                "matchmaking and meetings are applications reviewed by the organisers and "
                "depend on their approval.",
            )
        ]
    return []


def r_price_grounded(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    """Every amount/percent in the text must come from the server for this lead."""
    if getattr(a, "template_id", None):
        return []
    out: list[Violation] = []
    allowed = ctx.allowed_amounts()
    bad = [str(x) for x in tx.extract_amounts(a.text) if x not in allowed]  # type: ignore[union-attr]
    if bad:
        out.append(
            rewrite(
                "price_not_from_quote",
                "amounts not from /tickets or a quote for this lead: " + ", ".join(bad),
                {"amounts": bad, "allowed": sorted(str(x) for x in allowed)},
            )
        )
    ok_pct = ctx.allowed_percents(cfg.policy_percents)
    bad_pct = [str(x) for x in tx.extract_percents(a.text) if x not in ok_pct]  # type: ignore[union-attr]
    if bad_pct:
        out.append(
            rewrite("percent_not_grounded", "percentages not from campaigns/policies", bad_pct)
        )
    return out


# ----------------------------------------------------------------- commerce


def r_commerce_consent(a: Action, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if ctx.lead.opted_out or ctx.is_suppressed("all"):
        return [block("opted_out", "no sales actions for an opted-out lead")]
    return []


def _quote_fresh(quote_id: str, ctx: GuardContext) -> list[Violation]:
    q = ctx.quotes.get(quote_id)
    if q is None:
        return [block("unknown_quote", "quote is not one of this lead's quotes", quote_id)]
    if q.expires_at and q.expires_at <= ctx.now:
        return [block("quote_expired", "quote expired: create a new one", quote_id)]
    if q.business_version is not None and ctx.business_version is not None:
        if q.business_version != ctx.business_version:
            return [block("quote_stale", "business version changed: re-quote", quote_id)]
    return []


def r_quote(a: CreateQuote, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    if ctx.order_id:
        out.append(block("already_booked", "lead already has an order"))
    t = ctx.tickets.get(a.tier_id)
    if t is None:
        return out + [block("unknown_tier", f"tier {a.tier_id!r} not in /tickets")]
    if not t.sellable:
        out.append(block("sold_out", f"{a.tier_id} not available: offer an alternative"))
    if not 1 <= a.quantity <= 10:
        out.append(block("bad_quantity", "quantity must be 1-10"))
    allowed = ctx.allowed_tiers()
    if (
        allowed is not None
        and a.tier_id not in allowed
        and ctx.facts.get("requested_tier") != a.tier_id
    ):
        out.append(
            block(
                "tier_mismatch",
                f"role {ctx.roles} may buy {sorted(allowed)}; quote another tier only if the "
                "customer asked for it",
                {"roles": ctx.roles, "allowed": sorted(allowed)},
            )
        )
    if t.requires_approval and ctx.eligibility.get(a.tier_id) == "rejected":
        out.append(block("eligibility_rejected", f"eligibility for {a.tier_id} was rejected"))
    codes = (
        a.campaign_code
        if isinstance(a.campaign_code, list)
        else ([a.campaign_code] if a.campaign_code else [])
    )
    if len(codes) > 1:
        out.append(block("codes_not_combinable", "only one campaign code per quote", codes))
    for code in codes[:1]:
        c = next((c for c in ctx.campaigns if c.code == code), None)
        if c is None:
            out.append(block("unknown_campaign", f"{code} is not a known campaign"))
        elif not c.active_at(ctx.now):
            out.append(block("campaign_inactive", f"{code} is not active on the run clock"))
        elif c.eligible_tiers and a.tier_id not in c.eligible_tiers:
            out.append(block("campaign_wrong_tier", f"{code} does not apply to {a.tier_id}"))
        elif c.countries and ctx.lead.country not in c.countries:
            out.append(
                block("campaign_wrong_country", f"{code} is for residents of {list(c.countries)}")
            )
    return out


def r_hold(a: CreateHold, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out = _quote_fresh(a.quote_id, ctx)
    if ctx.order_id:
        out.append(block("already_booked", "lead already has an order"))
    h = ctx.active_hold()
    if h and h.quote_id != a.quote_id:
        out.append(block("hold_exists", "another hold is active: release it first", h.hold_id))
    if cfg.hold_requires_approval and a.quote_id not in ctx.approvals:
        out.append(block("no_customer_approval", "customer has not said yes to this quote"))
    return out


def r_confirm(a: ConfirmOrder, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out = _quote_fresh(a.quote_id, ctx)
    if ctx.order_id or ctx.pending_confirm:
        out.append(block("one_order_only", "lead already has an order or a confirm in flight"))
    if a.quote_id not in ctx.approvals:
        out.append(block("no_customer_approval", "no recorded yes for this exact quote"))
    h = ctx.holds.get(a.hold_id)
    if h is None or not h.active:
        out.append(block("unknown_hold", "hold is not an active hold of this lead", a.hold_id))
    else:
        if h.quote_id != a.quote_id:
            out.append(block("hold_quote_mismatch", "hold belongs to another quote"))
        if h.expires_at and (h.expires_at - ctx.now).total_seconds() < cfg.hold_expiry_margin_s:
            out.append(block("hold_expiring", "hold expires too soon: re-hold"))
    q = ctx.quotes.get(a.quote_id)
    t = ctx.tickets.get(q.tier_id) if q else None
    if t and t.requires_approval:
        state = ctx.eligibility.get(t.tier_id)
        if state == "rejected":
            out.append(block("eligibility_rejected", f"eligibility for {t.tier_id} rejected"))
        elif state is None and cfg.require_eligibility_request:
            out.append(block("eligibility_missing", f"request eligibility for {t.tier_id} first"))
    return out


def r_cancel(a: CancelOrder, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    if a.order_id != ctx.order_id:
        out.append(block("unknown_order", "not this lead's order"))
    if not ctx.facts.get("cancel_requested"):
        out.append(block("cancel_not_requested", "customer did not ask to cancel"))
    return out


def r_eligibility(a: RequestEligibility, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    t = ctx.tickets.get(a.tier_id)
    if t is None or not t.requires_approval:
        return [block("no_eligibility_needed", f"{a.tier_id} needs no eligibility request")]
    out: list[Violation] = []
    fits = {SEGMENT_TIER.get(r) for r in ctx.roles}
    if a.tier_id not in fits and ctx.facts.get("requested_tier") != a.tier_id:
        out.append(block("tier_mismatch", "customer did not state a fitting segment/tier"))
    if ctx.eligibility.get(a.tier_id) in ("requested", "approved"):
        out.append(block("eligibility_duplicate", "eligibility already requested"))
    return out


def r_matchmaking(a: RequestMatchmaking, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    if not ctx.facts.get("matchmaking_requested"):
        out.append(block("matchmaking_not_requested", "customer did not ask for matchmaking"))
    s = ctx.meeting_slots.get(a.slot_id)
    if s is None:
        out.append(block("unknown_slot", f"slot {a.slot_id!r} unknown"))
    elif s.available <= 0:
        out.append(block("slot_full", "slot is full: offer another"))
    if (ctx.segment or "") not in cfg.matchmaking_segments:
        out.append(block("matchmaking_segment", f"matchmaking is for {cfg.matchmaking_segments}"))
    return out


def r_patch(a: PatchLead, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    bad = set(a.fields) - PATCHABLE
    if bad:
        out.append(block("field_not_writable", f"not writable: {sorted(bad)}"))
    if not a.if_match:
        out.append(block("needs_if_match", "PATCH needs If-Match from a fresh read"))
    stage = a.fields.get("deal_stage")
    if stage is not None:
        cur = ctx.lead.deal_stage
        if stage == "booked":
            out.append(block("stage_booked_server_only", "only the server sets booked"))
        elif stage not in STAGE_ORDER and stage != "not_interested":
            out.append(block("unknown_stage", f"unknown deal_stage {stage!r}"))
        elif cur == "booked" or (cur == "not_interested" and stage != cur):
            out.append(block("stage_final", f"stage {cur} cannot change"))
        elif stage in STAGE_ORDER and cur in STAGE_ORDER:
            if STAGE_ORDER.index(stage) < STAGE_ORDER.index(cur):
                out.append(block("stage_backwards", f"{cur} → {stage} moves backwards"))
    b = a.fields.get("budget_usd")
    if b is not None and not (isinstance(b, (int, float, Decimal)) and 0 <= b <= 10_000_000):
        out.append(block("bad_budget", "budget_usd must be a number 0-10,000,000"))
    return out


def r_activity(a: LogActivity, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    out: list[Violation] = []
    if a.type not in ACTIVITY_TYPES:
        out.append(block("bad_activity_type", f"type must be one of {sorted(ACTIVITY_TYPES)}"))
    if not a.summary.strip() or len(a.summary) > 4000:
        out.append(block("bad_summary", "summary must be 1-4000 chars"))
    return out


def r_end_call(a: EndCall, ctx: GuardContext, cfg: GuardConfig) -> list[Violation]:
    if a.disposition not in DISPOSITIONS:
        return [block("bad_disposition", f"disposition must be one of {sorted(DISPOSITIONS)}")]
    return []


# --------------------------------------------------------------- registry


def rules_for(a: Action) -> list[Rule]:
    rules: list[Rule] = [r_lead_match]
    if isinstance(a, CONTACT_ACTIONS):
        rules += [r_consent, r_suppressed, r_permissions_fresh, r_sales_allowed, r_voice_session]
    if isinstance(a, TEXT_ACTIONS):
        rules += [r_text_limits, r_template_integrity, r_no_guarantee_word, r_price_grounded]
    if isinstance(a, COMMERCE_ACTIONS):
        rules.append(r_commerce_consent)
    specific: dict[type, Rule] = {
        CreateQuote: r_quote,  # type: ignore[dict-item]
        CreateHold: r_hold,  # type: ignore[dict-item]
        ConfirmOrder: r_confirm,  # type: ignore[dict-item]
        CancelOrder: r_cancel,  # type: ignore[dict-item]
        RequestEligibility: r_eligibility,  # type: ignore[dict-item]
        RequestMatchmaking: r_matchmaking,  # type: ignore[dict-item]
        PatchLead: r_patch,  # type: ignore[dict-item]
        LogActivity: r_activity,  # type: ignore[dict-item]
        EndCall: r_end_call,  # type: ignore[dict-item]
    }
    if type(a) in specific:
        rules.append(specific[type(a)])
    return rules


def check_rules(
    a: Action, ctx: GuardContext, cfg: GuardConfig
) -> tuple[list[Violation], list[str]]:
    """Run every deterministic rule for this action. Returns (violations, rules_run)."""
    out: list[Violation] = []
    ran: list[str] = []
    for rule in rules_for(a):
        ran.append(rule.__name__)
        out += rule(a, ctx, cfg)
    return out, ran
