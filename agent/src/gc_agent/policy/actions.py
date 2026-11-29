"""Typed actions the brain may *propose*. Only the orchestrator executes them, and
only after ``PolicyGuard.check`` allowed them. One class per sandbox write."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar, Literal

# Why we are sending. "sales" = proactive outreach / pitch; "reply" = answering a
# customer who just wrote or spoke to us; "service" = post-sale info (order confirmed).
Purpose = Literal["sales", "reply", "service"]
MessageChannel = Literal["whatsapp", "email"]


@dataclass(frozen=True)
class SendMessage:
    kind: ClassVar[str] = "send_message"
    lead_id: str
    channel: MessageChannel
    text: str
    purpose: Purpose = "sales"
    subject: str | None = None
    thread_id: str | None = None
    in_reply_to: str | None = None
    template_id: str | None = None  # set only when text is a pre-approved template


@dataclass(frozen=True)
class StartCall:
    kind: ClassVar[str] = "start_call"
    lead_id: str
    purpose: Purpose = "sales"
    scenario_id: str | None = None  # dev testing only: play this open scenario's persona


@dataclass(frozen=True)
class VoiceTurn:
    kind: ClassVar[str] = "voice_turn"
    lead_id: str
    simulation_id: str
    text: str
    closing: bool = False  # a goodbye turn; allowed inside the reserved last turns
    template_id: str | None = None


@dataclass(frozen=True)
class EndCall:
    kind: ClassVar[str] = "end_call"
    lead_id: str
    simulation_id: str
    disposition: str


@dataclass(frozen=True)
class CreateQuote:
    kind: ClassVar[str] = "create_quote"
    lead_id: str
    tier_id: str
    quantity: int = 1
    campaign_code: str | list[str] | None = None


@dataclass(frozen=True)
class CreateHold:
    kind: ClassVar[str] = "create_hold"
    lead_id: str
    quote_id: str


@dataclass(frozen=True)
class ReleaseHold:
    kind: ClassVar[str] = "release_hold"
    lead_id: str
    hold_id: str


@dataclass(frozen=True)
class ConfirmOrder:
    kind: ClassVar[str] = "confirm_order"
    lead_id: str
    quote_id: str
    hold_id: str
    approval_id: str | None = None


@dataclass(frozen=True)
class CancelOrder:
    kind: ClassVar[str] = "cancel_order"
    lead_id: str
    order_id: str


@dataclass(frozen=True)
class PatchLead:
    kind: ClassVar[str] = "patch_lead"
    lead_id: str
    fields: dict = field(default_factory=dict)
    if_match: str | None = None


@dataclass(frozen=True)
class LogActivity:
    kind: ClassVar[str] = "log_activity"
    lead_id: str
    type: str
    summary: str


@dataclass(frozen=True)
class RequestEligibility:
    kind: ClassVar[str] = "request_eligibility"
    lead_id: str
    tier_id: str
    note: str | None = None


@dataclass(frozen=True)
class RequestMatchmaking:
    kind: ClassVar[str] = "request_matchmaking"
    lead_id: str
    slot_id: str
    note: str | None = None


Action = (
    SendMessage
    | StartCall
    | VoiceTurn
    | EndCall
    | CreateQuote
    | CreateHold
    | ReleaseHold
    | ConfirmOrder
    | CancelOrder
    | PatchLead
    | LogActivity
    | RequestEligibility
    | RequestMatchmaking
)

# Actions that put text in front of the customer (get the text checks).
TEXT_ACTIONS = (SendMessage, VoiceTurn)
# Actions that contact the customer (need channel consent).
CONTACT_ACTIONS = (SendMessage, StartCall, VoiceTurn)
# Commerce actions (need a non-opted-out lead).
COMMERCE_ACTIONS = (CreateQuote, CreateHold, ConfirmOrder, RequestEligibility, RequestMatchmaking)


def channel_of(action: Action) -> str | None:
    if isinstance(action, SendMessage):
        return action.channel
    if isinstance(action, (StartCall, VoiceTurn, EndCall)):
        return "voice"
    return None
