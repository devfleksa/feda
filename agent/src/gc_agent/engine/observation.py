"""What the brain's extract step reports about one inbound message or voice turn.
This is the contract between the LLM (and Jev) and the deterministic engine:
the engine never reads raw text, only this."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from gc_agent.engine.tuning import GOALS, OBJECTIONS, ROLES

Intent = Literal["accept", "decline", "defer", "question", "objection", "info", "other"]
TIERS = ("pass_student", "pass_founder", "pass_investor", "pass_community")


class Observation(BaseModel):
    roles: list[str] = Field(default_factory=list)  # roles the customer states about themselves
    goals: list[str] = Field(default_factory=list)  # taxonomy tags (tuning.GOALS)
    goals_other: list[str] = Field(default_factory=list)  # stated goals outside the taxonomy
    goals_none: bool = False  # "nothing specific", "just curious"
    budget_usd: Decimal | None = None  # what they said they can spend in total
    price_sensitivity: Literal["low", "medium", "high"] | None = None
    seats: int | None = None
    evidence: str | None = None  # e.g. ".edu address", "angel investor in 5 startups"
    objections: list[str] = Field(default_factory=list)
    requested_tier: str | None = None  # they named a ticket they want
    questions: list[str] = Field(default_factory=list)  # questions we must answer
    intent: Intent = "other"
    accepts: bool = False  # an explicit yes to the offer on the table
    asks_price: bool = False  # asked what it costs / how to buy
    wants_details: bool = False  # "send me the details / the offer / a summary" (in writing)
    closing: bool = False  # only thanks / goodbye / "no more questions": nothing new to answer
    language: str | None = None
    preferred_channel: Literal["whatsapp", "email", "voice"] | None = None  # "e-posta ile gönderin"
    _degraded: bool = PrivateAttr(default=False)  # extract failed; this is a safe fallback

    @classmethod
    def degraded(cls, **fields: object) -> Observation:
        """A neutral observation for when extraction failed (or partly failed)."""
        obs = cls.model_validate({"intent": "other", **fields})
        obs._degraded = True
        return obs

    @property
    def is_degraded(self) -> bool:
        return self._degraded

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        out = [r if r in ROLES else "other" for r in (x.strip().lower() for x in v) if r]
        return sorted(set(out))

    @field_validator("goals")
    @classmethod
    def _goals(cls, v: list[str]) -> list[str]:
        return sorted({g for g in (x.strip().lower() for x in v) if g in GOALS})

    @field_validator("objections")
    @classmethod
    def _objections(cls, v: list[str]) -> list[str]:
        out = [o if o in OBJECTIONS else "other" for o in (x.strip().lower() for x in v) if o]
        return sorted(set(out))

    @field_validator("requested_tier")
    @classmethod
    def _tier(cls, v: str | None) -> str | None:
        return v if v in TIERS else None

    @field_validator("seats")
    @classmethod
    def _seats(cls, v: int | None) -> int | None:
        return v if v is None or 1 <= v <= 10 else None
