"""What the orchestrator needs from the brain. LLM implementations live in
``gc_agent.brain``; tests use fakes. The engine never sees raw text: the extractor
turns text into an ``Observation``, the composer turns moves into text."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from gc_agent.engine import LeadState, Move, Observation


@dataclass
class Composed:
    text: str
    subject: str | None = None  # e-mail only


@dataclass
class TalkContext:
    channel: str  # voice | whatsapp | email
    language: str  # tr | en: the language to answer in
    facts: str  # grounded fact sheet (event, tickets, campaigns, policies)
    recent: list[str] = field(default_factory=list)  # "customer[ch]: …" / "agent[ch]: …"
    known: dict = field(default_factory=dict)  # what we already know: never re-ask it


class Extractor(Protocol):
    async def extract(self, text: str, state: LeadState, talk: TalkContext) -> Observation: ...


class Composer(Protocol):
    async def compose(
        self,
        moves: list[Move],
        state: LeadState,
        talk: TalkContext,
        feedback: str | None = None,
    ) -> Composed: ...
