"""Per-lead state the engine reads and the reducer (``step.py``) updates: the needs
profile, commerce (quotes, hold, order, eligibility) and conversation flags.
Serialisable with ``model_dump_json`` so the store can keep one snapshot per lead."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from gc_agent.engine.observation import Observation
from gc_agent.engine.profile import NeedsProfile
from gc_agent.policy.context import money, parse_time


class QuoteRec(BaseModel):
    quote_id: str
    tier_id: str
    quantity: int = 1
    campaign_code: str | None = None
    base_price: Decimal | None = None
    discount: Decimal | None = None
    final_price: Decimal | None = None
    eligible_campaigns: list[dict] = Field(default_factory=list)  # [{code, discount_usd}]
    expires_at: datetime | None = None
    business_version: int | None = None
    seq: int = 0

    @classmethod
    def from_api(cls, q: dict, seq: int = 0) -> QuoteRec:
        code = q.get("campaign_code")
        if isinstance(code, list):
            code = code[0] if len(code) == 1 else None
        return cls(
            quote_id=q.get("quote_id") or q.get("id"),
            tier_id=q.get("tier_id", ""),
            quantity=int(q.get("quantity") or 1),
            campaign_code=code or None,
            base_price=money(q.get("base_price_usd")),
            discount=money(q.get("discount_usd")),
            final_price=money(q.get("final_price_usd")),
            eligible_campaigns=list(q.get("eligible_campaigns") or []),
            expires_at=parse_time(q.get("expires_at")),
            business_version=q.get("business_version"),
            seq=seq,
        )

    def fresh(self, now: datetime, business_version: int | None) -> bool:
        if self.expires_at and now >= self.expires_at:
            return False
        if business_version is not None and self.business_version is not None:
            return self.business_version == business_version
        return True


def best_campaign_code(eligible: list[dict], exclude: list[str] = ()) -> str | None:
    """The code the *server* says saves most (largest ``discount_usd``); no price maths."""
    best: tuple[Decimal, str] | None = None
    for c in eligible:
        code, d = c.get("code"), money(c.get("discount_usd"))
        if not code or code in exclude or d is None or d <= 0:
            continue
        if best is None or d > best[0] or (d == best[0] and code < best[1]):
            best = (d, code)
    return best[1] if best else None


class Hold(BaseModel):
    hold_id: str
    quote_id: str
    expires_at: datetime | None = None

    def active(self, now: datetime) -> bool:
        return self.expires_at is None or now < self.expires_at


class Order(BaseModel):
    order_id: str
    quote_id: str | None = None
    tier_id: str | None = None
    state: str = "confirmed_mock"  # confirmed_mock | pending_approval


class Commerce(BaseModel):
    quotes: dict[str, QuoteRec] = Field(default_factory=dict)
    bad_codes: dict[str, list[str]] = Field(default_factory=dict)  # tier → codes the server refused
    presented_quote_id: str | None = None
    accepted_quote_id: str | None = None  # the customer said yes to this quote
    approval_missing: bool = False  # confirm said GUEST_CONFIRMATION_MISSING
    yes_asks: int = 0
    hold: Hold | None = None
    order: Order | None = None
    eligibility: dict[str, str] = Field(
        default_factory=dict
    )  # tier → required|requested|approved|rejected
    eligibility_at: dict[str, datetime] = Field(default_factory=dict)  # tier → requested at
    sold_out: list[str] = Field(default_factory=list)
    matchmaking_suggested: bool = False
    matchmaking_requested: bool = False

    def fresh_quotes(self, tier: str, seats: int, now: datetime, bv: int | None) -> list[QuoteRec]:
        qs = [
            q
            for q in self.quotes.values()
            if q.tier_id == tier and q.quantity == seats and q.fresh(now, bv)
        ]
        return sorted(qs, key=lambda q: q.seq)

    def best_code(self, tier: str, seats: int, now: datetime, bv: int | None) -> str | None:
        qs = self.fresh_quotes(tier, seats, now, bv)
        if not qs:
            return None
        return best_campaign_code(qs[-1].eligible_campaigns, self.bad_codes.get(tier, []))

    def next_quote(self, tier: str, seats: int, now: datetime, bv: int | None) -> str | None | bool:
        """The two-quote campaign check. Returns the campaign code to quote with next
        (``None`` = a probe without a code), or ``False`` when no further quote is needed."""
        qs = self.fresh_quotes(tier, seats, now, bv)
        if not qs:
            return None  # probe: the server tells us which campaigns apply
        best = self.best_code(tier, seats, now, bv)
        if best and not any(q.campaign_code == best for q in qs):
            return best
        return False

    def offer_quote(self, tier: str, seats: int, now: datetime, bv: int | None) -> QuoteRec | None:
        """The quote we present: the best-code quote if we have it, else the probe."""
        qs = self.fresh_quotes(tier, seats, now, bv)
        if not qs:
            return None
        best = self.best_code(tier, seats, now, bv)
        if best:
            coded = [q for q in qs if q.campaign_code == best]
            if coded:
                return coded[-1]
        plain = [q for q in qs if not q.campaign_code]
        return (plain or qs)[-1]

    def presented(self) -> QuoteRec | None:
        return self.quotes.get(self.presented_quote_id or "")

    def accepted(self) -> QuoteRec | None:
        return self.quotes.get(self.accepted_quote_id or "")

    def forget_quote(self, quote_id: str | None) -> None:
        if not quote_id:
            return
        self.quotes.pop(quote_id, None)
        if self.presented_quote_id == quote_id:
            self.presented_quote_id = None
        if self.accepted_quote_id == quote_id:
            self.accepted_quote_id = None
        if self.hold and self.hold.quote_id == quote_id:
            self.hold = None


class Conversation(BaseModel):
    permissions: dict = Field(default_factory=dict)  # from /runs/{id}/state
    opted_out_all: bool = False
    ever_replied: bool = False
    declined: bool = False
    reopened: bool = False
    touches: int = 0  # outbound sales messages since the customer last replied
    discovery_turns: int = 0
    hook_delivered: bool = False
    evidence_asked: bool = False
    # Slots we already asked (role_confirm, goals, budget, …): never ask the same one
    # twice; the persona often ignores the question (run v0.3: "founder, investor,
    # professional or student?" asked 3× to lead_001).
    asked_slots: list[str] = Field(default_factory=list)
    # We acknowledged a closing / defer and nothing new came since: stay quiet on the
    # next "thanks, no more questions" (run v0.3: 13-message thank-you ping-pong).
    closing_acked: bool = False
    objection_answers: dict[str, int] = Field(default_factory=dict)  # type → times answered
    asked_price: bool = False  # asked about price / wants to buy → offer now
    booking_announced: bool = False
    closed_announced: bool = False  # close_politely sent once
    last_channel: str | None = None
    pending: Observation | None = None  # inbound we still owe an answer to
    notices: list[str] = Field(default_factory=list)  # e.g. sold_out:pass_founder


class LeadState(BaseModel):
    lead_id: str
    deal_stage: str = "new"  # CRM stage as last seen / patched
    crm_budget: Decimal | None = None  # budget_usd we last wrote to the CRM
    # CRM says booked but GET /orders has no active order (sc_07 expects exactly one
    # order for such a lead): /orders wins, the lead is sold to like any other.
    crm_booked_without_order: bool = False
    profile: NeedsProfile = Field(default_factory=NeedsProfile)
    commerce: Commerce = Field(default_factory=Commerce)
    convo: Conversation = Field(default_factory=Conversation)
    seq: int = 0

    @classmethod
    def from_crm(cls, lead: dict, run_state_lead: dict | None, tuning) -> LeadState:
        """``lead`` from GET /leads/{id}; ``run_state_lead`` from GET /runs/{id}/state
        (the only place that carries permissions and deal_stage)."""
        rs = run_state_lead or {}
        perms = dict(rs.get("permissions") or lead.get("permissions") or {})
        return cls(
            lead_id=lead.get("id") or rs.get("lead_id"),
            deal_stage=rs.get("deal_stage") or lead.get("deal_stage") or "new",
            profile=NeedsProfile.from_crm(lead, tuning),
            convo=Conversation(permissions=perms, opted_out_all=bool(perms.get("opted_out_all"))),
        )
