"""The ticket catalog: what each tier delivers, built from live /tickets, /agenda,
/meeting-slots and /campaigns. Coverage is computed from it, so an agenda or
inventory change in a hidden run flows into the recommendation by itself."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from gc_agent.policy.context import money, parse_time


def _rows(x: Any) -> list[dict]:
    if isinstance(x, dict):
        x = x.get("data", [])
    return list(x or [])


class Session(BaseModel):
    id: str
    title: str
    date: str | None = None
    start: str | None = None
    end: str | None = None
    track: str | None = None
    capacity: int | None = None
    registered: int | None = None
    status: str | None = None
    access: list[str] = Field(default_factory=list)

    @property
    def application(self) -> bool:
        return self.status == "application_required"

    @property
    def fill(self) -> float | None:
        if self.capacity and self.registered is not None:
            return self.registered / self.capacity
        return None


class Slot(BaseModel):
    id: str
    date: str | None = None
    start_time: str | None = None
    type: str = ""
    available: int | None = None


class Tier(BaseModel):
    id: str
    name: str
    list_price: Decimal
    requires_approval: bool = False
    includes: list[str] = Field(default_factory=list)
    excludes: list[str] = Field(default_factory=list)
    available: int | None = None
    state: str = "open"


class Campaign(BaseModel):
    code: str
    name: str = ""
    tiers: list[str] = Field(default_factory=list)
    ends_at: datetime | None = None


class Catalog(BaseModel):
    tiers: dict[str, Tier]
    sessions: list[Session] = Field(default_factory=list)
    slots: list[Slot] = Field(default_factory=list)
    campaigns: list[Campaign] = Field(default_factory=list)
    business_version: int | None = None

    @classmethod
    def from_api(
        cls,
        tickets: Any,
        agenda: Any = None,
        meeting_slots: Any = None,
        campaigns: Any = None,
        business_version: int | None = None,
    ) -> Catalog:
        tiers = {}
        for t in _rows(tickets):
            a = t.get("availability") or {}
            tiers[t["id"]] = Tier(
                id=t["id"],
                name=t.get("name", t["id"]),
                list_price=money(t.get("price_usd")) or Decimal("0"),
                requires_approval=bool(t.get("requires_approval")),
                includes=list(t.get("includes") or []),
                excludes=list(t.get("excludes") or []),
                available=a.get("available"),
                state=a.get("state", "open"),
            )
        return cls(
            tiers=tiers,
            sessions=[Session.model_validate(s) for s in _rows(agenda)],
            slots=[Slot.model_validate(s) for s in _rows(meeting_slots)],
            campaigns=[
                Campaign(
                    code=c["code"],
                    name=c.get("name", ""),
                    tiers=list(c.get("eligible_tiers") or []),
                    ends_at=parse_time(c.get("ends_at")),
                )
                for c in _rows(campaigns)
            ],
            business_version=business_version,
        )

    # ------------------------------------------------------------------ reads

    def sellable(self, tier_id: str, seats: int = 1) -> bool:
        t = self.tiers.get(tier_id)
        if t is None or t.state != "open":
            return False
        return t.available is None or t.available >= seats

    def session(self, sid: str) -> Session | None:
        return next((s for s in self.sessions if s.id == sid), None)

    def campaign(self, code: str | None) -> Campaign | None:
        return next((c for c in self.campaigns if c.code == code), None) if code else None

    def has(self, tier_id: str, key: str) -> bool:
        """Does this tier give access to an offering key (``ag_NN`` or ``inc:<word>``)?"""
        if key.startswith("inc:"):
            word = key[4:].lower()
            t = self.tiers.get(tier_id)
            return bool(t) and any(word in inc.lower() for inc in t.includes)
        s = self.session(key)
        return bool(s) and tier_id in s.access

    def goal_score(self, tier_id: str, goal: str, relevance: dict[str, dict[str, float]]) -> float:
        rel = relevance.get(goal, {})
        return max((w for k, w in rel.items() if self.has(tier_id, k)), default=0.0)

    def coverage(
        self, tier_id: str, goals: list[str], relevance: dict[str, dict[str, float]]
    ) -> float:
        """Share of the customer's goals this tier serves (0..1); 0 when no goals."""
        if not goals:
            return 0.0
        return sum(self.goal_score(tier_id, g, relevance) for g in goals) / len(goals)

    def goal_offers(
        self,
        tier_id: str,
        goals: list[str],
        relevance: dict[str, dict[str, float]],
        limit: int = 3,
    ) -> list[str]:
        """The offering keys of this tier that serve the goals best (for 'why this ticket')."""
        best: dict[str, float] = {}
        for g in goals:
            for k, w in relevance.get(g, {}).items():
                if w >= 0.5 and self.has(tier_id, k):
                    best[k] = max(best.get(k, 0.0), w)
        return [k for k, _ in sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))][:limit]

    def describe(self, key: str, scarcity_ratio: float = 0.9) -> dict:
        """Grounded facts about one offering, for the composer (nothing invented)."""
        if key.startswith("inc:"):
            word = key[4:].lower()
            for t in self.tiers.values():
                for inc in t.includes:
                    if word in inc.lower():
                        return {"key": key, "title": inc}
            return {"key": key, "title": key[4:]}
        s = self.session(key)
        if s is None:
            return {"key": key, "title": key}
        d: dict[str, Any] = {
            "key": key,
            "title": s.title,
            "date": s.date,
            "start": s.start,
            "track": s.track,
            "application_only": s.application,
        }
        if s.fill is not None and s.fill >= scarcity_ratio:
            d["nearly_full"] = {"registered": s.registered, "capacity": s.capacity}
        return d
