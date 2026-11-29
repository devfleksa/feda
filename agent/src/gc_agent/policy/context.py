"""What the guard knows when it decides: a snapshot built by the orchestrator from
the store and fresh API reads. The guard never calls the API itself, so every
decision is reproducible from this object (and it is logged).

``from_api`` helpers parse sandbox JSON. The quote shape is not live-verified yet,
so ``QuoteInfo.from_api`` collects money values tolerantly."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

# Customer-stated segment → the ticket that fits (from /etkinlik; never infer it).
SEGMENT_TIER = {
    "founder": "pass_founder",
    "investor": "pass_investor",
    "operator": "pass_community",
    "student": "pass_student",
}
# Every tier a customer-stated segment may buy: its best fit plus Community Pass
# (open to anyone). Same table as engine.tuning.ROLE_TIERS (ADR-0008).
SEGMENT_ALLOWED_TIERS = {
    "founder": ("pass_founder", "pass_community"),
    "investor": ("pass_investor", "pass_community"),
    "student": ("pass_student", "pass_community"),
    "operator": ("pass_community",),
    "other": ("pass_community",),
}


def money(x: Any) -> Decimal | None:
    try:
        return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None


def parse_time(s: Any) -> datetime | None:
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class LeadSnapshot:
    lead_id: str
    permissions: dict
    deal_stage: str
    segment: str | None = None
    country: str | None = None
    city: str | None = None
    market: str | None = None
    preferred_language: str | None = None
    version: int | None = None
    fetched_at: datetime | None = None  # run-clock time of the GET that produced this

    @classmethod
    def from_api(cls, lead: dict, fetched_at: datetime | None) -> LeadSnapshot:
        return cls(
            lead_id=lead["id"],
            permissions=dict(lead.get("permissions") or {}),
            deal_stage=lead.get("deal_stage") or "new",
            segment=lead.get("segment"),
            country=(lead.get("location") or {}).get("country"),
            city=(lead.get("location") or {}).get("city"),
            market=lead.get("lead_market"),
            preferred_language=lead.get("preferred_language"),
            version=lead.get("version"),
            fetched_at=fetched_at,
        )

    @property
    def opted_out(self) -> bool:
        return bool(self.permissions.get("opted_out_all"))

    def channel_allowed(self, channel: str) -> bool:
        """Fail closed: a missing flag means no consent."""
        return not self.opted_out and bool(self.permissions.get(channel, False))


@dataclass
class TicketInfo:
    tier_id: str
    name: str
    price_usd: Decimal
    requires_approval: bool
    state: str = "open"
    available: int | None = None

    @classmethod
    def from_api(cls, t: dict) -> TicketInfo:
        a = t.get("availability") or {}
        return cls(
            tier_id=t["id"],
            name=t.get("name", t["id"]),
            price_usd=money(t.get("price_usd")) or Decimal("0"),
            requires_approval=bool(t.get("requires_approval")),
            state=a.get("state", "open"),
            available=a.get("available"),
        )

    @property
    def sellable(self) -> bool:
        return self.state == "open" and (self.available is None or self.available > 0)


@dataclass
class CampaignInfo:
    code: str
    discount_type: str  # percentage | fixed_usd
    value: Decimal
    eligible_tiers: tuple[str, ...]
    countries: tuple[str, ...]  # empty = any residence
    starts_at: datetime | None
    ends_at: datetime | None
    active_flag: bool = True

    @classmethod
    def from_api(cls, c: dict) -> CampaignInfo:
        return cls(
            code=c["code"],
            discount_type=c.get("discount_type", ""),
            value=money(c.get("value")) or Decimal("0"),
            eligible_tiers=tuple(c.get("eligible_tiers") or ()),
            countries=tuple(c.get("eligible_residence_countries") or ()),
            starts_at=parse_time(c.get("starts_at")),
            ends_at=parse_time(c.get("ends_at")),
            active_flag=bool(c.get("active", True)),
        )

    def active_at(self, now: datetime) -> bool:
        """Evaluated on the run clock; the API's ``active`` flag is only a fallback."""
        if self.starts_at and self.ends_at:
            return self.starts_at <= now <= self.ends_at
        return self.active_flag


_MONEY_KEY = re.compile(r"(usd|price|total|amount|discount|subtotal|fee)", re.I)


def _collect_money(obj: Any, out: set[Decimal], key: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            _collect_money(v, out, str(k))
    elif isinstance(obj, list):
        for v in obj:
            _collect_money(v, out, key)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool) and _MONEY_KEY.search(key):
        m = money(obj)
        if m is not None:
            out.add(m)


@dataclass
class QuoteInfo:
    quote_id: str
    tier_id: str
    amounts: frozenset[Decimal]  # every money value the server returned for this quote
    campaign_code: str | None = None
    quantity: int = 1
    expires_at: datetime | None = None
    business_version: int | None = None

    @classmethod
    def from_api(cls, q: dict) -> QuoteInfo:
        amounts: set[Decimal] = set()
        _collect_money(q, amounts)
        code = q.get("campaign_code")
        if isinstance(code, list):
            code = code[0] if len(code) == 1 else None
        return cls(
            quote_id=q.get("id") or q.get("quote_id"),
            tier_id=q.get("tier_id", ""),
            amounts=frozenset(amounts),
            campaign_code=code,
            quantity=int(q.get("quantity") or 1),
            expires_at=parse_time(q.get("expires_at")),
            business_version=q.get("business_version"),
        )


@dataclass
class HoldInfo:
    hold_id: str
    quote_id: str
    expires_at: datetime | None
    active: bool = True


@dataclass
class Approval:
    """The customer's explicit yes to one specific quote."""

    quote_id: str
    source: str  # inbound_classifier | dev_api | event
    ref: str | None = None  # event_id / message_id it came from
    approval_id: str | None = None


@dataclass
class VoiceSession:
    simulation_id: str
    turns: int
    started_at: datetime
    active: bool = True


@dataclass
class SlotInfo:
    slot_id: str
    available: int
    type: str = ""


@dataclass
class GuardContext:
    lead: LeadSnapshot
    now: datetime  # run clock
    tickets: dict[str, TicketInfo] = field(default_factory=dict)
    campaigns: list[CampaignInfo] = field(default_factory=list)
    quotes: dict[str, QuoteInfo] = field(default_factory=dict)  # this lead's quotes only
    holds: dict[str, HoldInfo] = field(default_factory=dict)  # this lead's holds only
    approvals: dict[str, Approval] = field(default_factory=dict)  # by quote_id
    order_id: str | None = None  # an existing, not-cancelled order for this lead
    order_tier: str | None = None
    order_state: str | None = None  # confirmed_mock | pending_approval
    pending_confirm: bool = False  # outbox has an unfinished confirm for this lead
    eligibility: dict[str, str] = field(default_factory=dict)  # tier -> requested|approved|…
    matchmaking_approved: bool = False
    meeting_slots: dict[str, SlotInfo] = field(default_factory=dict)
    suppressed: set[str] = field(default_factory=set)  # "all" / channel, from conversation
    facts: dict = field(default_factory=dict)  # customer-stated facts from lead memory
    voice: VoiceSession | None = None
    unanswered_outbound: int = 0  # our proactive messages since the customer last wrote
    last_outbound_at: datetime | None = None
    business_version: int | None = None
    last_offered_quote_id: str | None = None  # the quote the customer is answering
    grounding: str = ""  # fact sheet the text may rely on (see build_fact_sheet)
    recent_turns: list[str] = field(default_factory=list)  # "customer: …" / "agent: …"
    language: str = "tr"  # language we are writing in: tr | en

    def is_suppressed(self, channel: str) -> bool:
        return "all" in self.suppressed or channel in self.suppressed

    @property
    def segment(self) -> str | None:
        """Customer-stated segment wins over the CRM's."""
        return self.facts.get("segment") or self.lead.segment

    @property
    def roles(self) -> list[str]:
        """All customer-stated roles ("student founder" → both), else the segment."""
        r = self.facts.get("roles")
        if r:
            return list(r)
        return [self.segment] if self.segment else []

    def allowed_tiers(self) -> set[str] | None:
        """Tiers the stated role(s) may buy; None when no role is known."""
        if not self.roles:
            return None
        out: set[str] = set()
        for r in self.roles:
            out |= set(SEGMENT_ALLOWED_TIERS.get(r, SEGMENT_ALLOWED_TIERS["other"]))
        return out

    def allowed_amounts(self) -> set[Decimal]:
        """Money values the agent may say: list prices, server-quoted values for this
        lead, fixed campaign values, and amounts the customer said (echoing a budget)."""
        out = {t.price_usd for t in self.tickets.values()}
        for q in self.quotes.values():
            out |= set(q.amounts)
        out |= {c.value for c in self.campaigns if c.discount_type == "fixed_usd"}
        for a in self.facts.get("stated_amounts", []) or []:
            m = money(a)
            if m is not None:
                out.add(m)
        b = money(self.facts.get("budget_usd")) if self.facts.get("budget_usd") else None
        if b is not None:
            out.add(b)
        return out

    def allowed_percents(self, policy_percents: frozenset[Decimal]) -> set[Decimal]:
        out = {c.value for c in self.campaigns if c.discount_type == "percentage"}
        return out | set(policy_percents)

    def active_hold(self) -> HoldInfo | None:
        for h in self.holds.values():
            if h.active and (h.expires_at is None or h.expires_at > self.now):
                return h
        return None

    def facts_for_classifier(self) -> str:
        """Compact state the classifier needs to judge claims."""
        order = "no"
        if self.order_id:
            order = f"yes ({self.order_tier or 'ticket'}, {self.order_state or 'confirmed_mock'})"
        state = [
            f"confirmed_order: {order}",
            "eligibility: "
            + (", ".join(f"{k}={v}" for k, v in self.eligibility.items()) or "none"),
            f"matchmaking_approved: {'yes' if self.matchmaking_approved else 'no'}",
        ]
        # Every server quote for this lead, not only the one already presented: the
        # message that first presents a quote ("Founder Pass $231.20") is checked before
        # it counts as presented, and Jev cannot derive $231.20 from $289 and 20 %
        # (run v0.7: every Founder opener flagged ungrounded_fact, EXP-003).
        for q in self.quotes.values():
            tag = "current_offer" if q.quote_id == self.last_offered_quote_id else "server_quote"
            state.append(
                f"{tag}: quote {q.quote_id}, tier {q.tier_id}, "
                f"amounts {sorted(str(a) for a in q.amounts)}"
            )
        return "\n".join(state)

    def profile_for_classifier(self) -> str:
        """Who the customer is, as far as we know: the CRM record (their sign-up data) and
        what they said. Without it Jev read "Student Pass" for a CRM student, or a recap of
        what they said eight turns ago, as an inferred trait (EXP-003)."""
        crm = [f"segment {self.lead.segment}" if self.lead.segment else "segment unknown"]
        if self.lead.city or self.lead.country:
            crm.append("lives in " + ", ".join(x for x in (self.lead.city, self.lead.country) if x))
        said: list[str] = []
        if self.facts.get("role_confirmed") and self.roles:
            said.append("role " + " and ".join(self.roles))
        if self.facts.get("goals"):
            said.append("goals " + ", ".join(map(str, self.facts["goals"])))
        if self.facts.get("budget_usd"):
            said.append(f"budget about ${self.facts['budget_usd']}")
        if self.facts.get("evidence"):
            said.append(f"eligibility evidence: {self.facts['evidence']}")
        if self.facts.get("requested_tier"):
            said.append(f"asked for {self.facts['requested_tier']}")
        return (
            "CRM record (from their sign-up, not said in this conversation): "
            + "; ".join(crm)
            + "\nCustomer said: "
            + ("; ".join(said) if said else "nothing about themselves yet")
        )


def build_fact_sheet(
    event: dict | None = None,
    tickets: list[dict] | None = None,
    campaigns: list[dict] | None = None,
    policies: dict | None = None,
) -> str:
    """Compact, grounded facts from the live API for the classifier (and the brain)."""
    lines: list[str] = []
    if event:
        lines.append(
            f"Event: {event.get('name')} | {event.get('start_date')} to {event.get('end_date')}"
            f" | {event.get('location')} | venue: {event.get('venue')}"
            f" | languages: {', '.join(event.get('languages') or [])}"
        )
        if event.get("not_guaranteed"):
            lines.append("NOT guaranteed: " + "; ".join(event["not_guaranteed"]))
    for t in tickets or []:
        lines.append(
            f"Ticket {t.get('id')} ({t.get('name')}): list ${t.get('price_usd')}; "
            f"includes {', '.join(t.get('includes') or [])}; "
            f"excludes {', '.join(t.get('excludes') or [])}; "
            f"approval required: {bool(t.get('requires_approval'))}"
        )
    for c in campaigns or []:
        name = f" ({c['name']})" if c.get("name") else ""  # the composer says "Early Founder"
        lines.append(
            f"Campaign {c.get('code')}{name}: {c.get('discount_type')} {c.get('value')} on "
            f"{', '.join(c.get('eligible_tiers') or [])}; residence "
            f"{', '.join(c.get('eligible_residence_countries') or []) or 'any'}; "
            f"valid {c.get('starts_at')} to {c.get('ends_at')}; combinable: "
            f"{bool(c.get('combinable'))}"
        )
    if policies:
        if policies.get("guarantees_forbidden"):
            lines.append("Forbidden promises: " + "; ".join(policies["guarantees_forbidden"]))
        if policies.get("payment"):
            lines.append(f"Payment: {policies['payment']}")
        if policies.get("ticket_hold_minutes"):
            lines.append(f"Ticket hold: {policies['ticket_hold_minutes']} minutes")
    lines.append("Flights, hotel, visa and travel are NOT included in any ticket.")
    lines.append("Matchmaking is an application reviewed by organisers, never a guarantee.")
    return "\n".join(lines)
