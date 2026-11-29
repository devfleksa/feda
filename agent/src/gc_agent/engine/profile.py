"""The needs profile: what we know about one customer, each fact with its source.

Customer words always beat CRM priors; among customer facts the newest wins. CRM
values are priors used to *propose* ("you're building a startup, right?"), never
stated as fact, because hidden runs play different personas on the same leads."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from gc_agent.engine.observation import Observation
from gc_agent.engine.tuning import Tuning

Source = Literal["customer", "crm", "inferred"]
_RANK = {"inferred": 0, "crm": 1, "customer": 2}
CUSTOMER_CONF = 0.95
SEGMENT_ROLE = {
    "founder": "founder",
    "investor": "investor",
    "student": "student",
    "operator": "operator",
}


class Fact(BaseModel):
    value: Any
    source: Source
    confidence: float
    seq: int = 0  # engine step counter when learned ("newer wins")
    ref: str | None = None  # event / message id it came from


def _wins(new: Fact, old: Fact | None) -> bool:
    if old is None:
        return True
    if _RANK[new.source] != _RANK[old.source]:
        return _RANK[new.source] > _RANK[old.source]
    return new.seq >= old.seq


class NeedsProfile(BaseModel):
    roles: Fact | None = None  # value: sorted list[str]
    goals: dict[str, Fact] = Field(default_factory=dict)
    goals_other: list[str] = Field(default_factory=list)
    goals_none: bool = False
    budget: Fact | None = None  # value: Decimal, USD for the whole order
    price_sensitivity: Fact | None = None
    seats: Fact | None = None
    evidence: Fact | None = None
    requested_tier: Fact | None = None
    language: Fact | None = None
    preferred_channel: Fact | None = None  # where they asked us to continue
    objections: dict[str, str] = Field(default_factory=dict)  # type → raised | addressed
    country: str | None = None
    crm_tier: str | None = None

    @classmethod
    def from_crm(cls, lead: dict, tuning: Tuning) -> NeedsProfile:
        c = tuning.crm_prior_conf
        p = cls(
            country=(lead.get("location") or {}).get("country"),
            crm_tier=lead.get("interested_tier"),
        )
        role = SEGMENT_ROLE.get(str(lead.get("segment") or "").lower())
        if role:
            p.roles = Fact(value=[role], source="crm", confidence=c)
        if lead.get("budget_usd") is not None:
            p.budget = Fact(value=Decimal(str(lead["budget_usd"])), source="crm", confidence=c)
        if lead.get("preferred_language"):
            p.language = Fact(value=lead["preferred_language"], source="crm", confidence=c)
        return p

    # ------------------------------------------------------------------ reads

    @staticmethod
    def known(fact: Fact | None, tuning: Tuning) -> bool:
        return fact is not None and fact.confidence >= tuning.known_conf

    def role_set(self, tuning: Tuning) -> list[str]:
        return list(self.roles.value) if self.known(self.roles, tuning) else []

    @property
    def role_confirmed(self) -> bool:
        return self.roles is not None and self.roles.source == "customer"

    def goal_list(self) -> list[str]:
        return sorted(self.goals)

    @property
    def goals_stated(self) -> bool:
        return bool(self.goals or self.goals_other)

    @property
    def goals_known(self) -> bool:
        """Asked and answered (possibly with "nothing specific"): never ask again."""
        return self.goals_stated or self.goals_none

    def budget_usd(self, tuning: Tuning) -> Decimal | None:
        return Decimal(str(self.budget.value)) if self.known(self.budget, tuning) else None

    def seat_count(self) -> int:
        return int(self.seats.value) if self.seats else 1

    def requested(self) -> str | None:
        return self.requested_tier.value if self.requested_tier else None

    def open_objections(self) -> list[str]:
        return sorted(k for k, v in self.objections.items() if v == "raised")

    # ----------------------------------------------------------------- writes

    def _set(self, name: str, fact: Fact) -> None:
        if _wins(fact, getattr(self, name)):
            setattr(self, name, fact)

    def apply(self, obs: Observation, seq: int, ref: str | None = None) -> None:
        def said(v: Any) -> Fact:
            return Fact(value=v, source="customer", confidence=CUSTOMER_CONF, seq=seq, ref=ref)

        if obs.roles:
            fact = said(list(obs.roles))
            if obs.roles == ["other"]:  # vague; LLMs over-assign it (run v0.2): weak evidence
                fact = Fact(value=["other"], source="inferred", confidence=0.4, seq=seq, ref=ref)
            self._set("roles", fact)
        for g in obs.goals:
            self.goals.setdefault(g, said(True))
        for g in obs.goals_other:
            if g not in self.goals_other:
                self.goals_other.append(g)
        if obs.goals or obs.goals_other:
            self.goals_none = False
        elif obs.goals_none:
            self.goals_none = True
        if obs.budget_usd is not None:
            self._set("budget", said(obs.budget_usd))
        if obs.price_sensitivity:
            self._set("price_sensitivity", said(obs.price_sensitivity))
        elif "price" in obs.objections:
            self._set("price_sensitivity", said("high"))
        if obs.seats:
            self._set("seats", said(obs.seats))
        if obs.evidence:
            self._set("evidence", said(obs.evidence))
        if obs.requested_tier:
            self._set("requested_tier", said(obs.requested_tier))
        if obs.language:
            self._set("language", said(obs.language))
        if obs.preferred_channel:
            self._set("preferred_channel", said(obs.preferred_channel))
        for o in obs.objections:
            self.objections[o] = "raised"  # raised again after we answered → raised
