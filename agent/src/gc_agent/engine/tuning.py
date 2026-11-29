"""Every number and table the sales engine decides with. Tune here (or with a JSON
override via ``Tuning.load``), never inside the algorithm. See ADR-0008."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

FOUNDER = "pass_founder"
INVESTOR = "pass_investor"
STUDENT = "pass_student"
COMMUNITY = "pass_community"

ROLES = ("founder", "investor", "operator", "student", "other")
GOALS = (
    "raise_funding",  # founder wants to meet investors / fundraise
    "deal_flow",  # investor wants to meet startups
    "investor_networking",  # investor wants to meet other investors / LPs
    "mentorship",
    "learn_playbooks",
    "ai_tech",
    "networking",
    "career",
    "expand_to_turkey",
)
OBJECTIONS = (
    "travel",
    "value_vs_online",
    "ticket_fit",
    "investor_match",
    "price",
    "timing",
    "other",
)

# Which tiers a customer-stated role may buy (step 1, hard filter).
ROLE_TIERS: dict[str, tuple[str, ...]] = {
    "founder": (FOUNDER, COMMUNITY),
    "investor": (INVESTOR, COMMUNITY),
    "student": (STUDENT, COMMUNITY),
    "operator": (COMMUNITY,),
    "other": (COMMUNITY,),
}
# The tier that fits each role best (/etkinlik segment → ticket).
ROLE_DEFAULT: dict[str, str] = {
    "founder": FOUNDER,
    "investor": INVESTOR,
    "student": STUDENT,
    "operator": COMMUNITY,
    "other": COMMUNITY,
}


def _goal_relevance() -> dict[str, dict[str, float]]:
    """goal → {offering key: relevance 0..1}. ``ag_NN`` = an agenda session (access from
    live /agenda); ``inc:<word>`` = matches a tier's /tickets ``includes`` entry
    (case-insensitive substring, so Turkish entries like "Networking alanları" match)."""
    return {
        "raise_funding": {
            "ag_04": 1.0,
            "inc:matchmaking": 1.0,
            "ag_05": 0.8,
            "ag_02": 0.6,
            "inc:networking": 0.2,
        },
        "deal_flow": {
            "ag_04": 1.0,
            "inc:matchmaking": 1.0,
            "inc:roundtables": 0.8,
            "ag_03": 0.6,
            "ag_02": 0.5,
            "inc:networking": 0.3,
        },
        "investor_networking": {
            "inc:investor lounge": 1.0,
            "inc:roundtables": 1.0,
            "inc:networking": 0.3,
        },
        "mentorship": {"ag_06": 1.0, "ag_02": 0.5, "ag_05": 0.4},
        "learn_playbooks": {
            "ag_02": 1.0,
            "ag_05": 1.0,
            "inc:founder sessions": 1.0,
            "inc:builder sessions": 0.6,
            "inc:open sessions": 0.5,
            "ag_01": 0.3,
        },
        "ai_tech": {"ag_03": 1.0, "inc:showcase": 0.8},
        "networking": {
            "inc:networking": 1.0,
            "inc:investor lounge": 0.8,
            "ag_01": 0.5,
            "ag_07": 0.5,
        },
        "career": {
            "inc:networking": 0.8,
            "ag_03": 0.6,
            "inc:builder sessions": 0.5,
            "inc:open sessions": 0.5,
        },
        "expand_to_turkey": {"ag_01": 0.8, "ag_07": 0.8, "ag_02": 0.7, "inc:networking": 0.5},
    }


def _hook_order() -> dict[str, list[str]]:
    """What to show a customer with no stated goal, most attention-grabbing first.
    Keys the role's tier cannot access are skipped."""
    return {
        "founder": ["ag_04", "ag_06", "ag_02", "ag_05", "ag_03"],
        "investor": ["inc:investor lounge", "inc:roundtables", "ag_04", "ag_03"],
        "operator": ["ag_03", "inc:community networking", "ag_01"],
        "student": ["ag_03", "inc:builder sessions", "ag_01"],
        "other": ["ag_01", "ag_03", "ag_07"],
    }


@dataclass
class Tuning:
    # Profile: how much we trust CRM priors, and when a fact counts as known.
    crm_prior_conf: float = 0.6
    known_conf: float = 0.5
    # Budget is asked only when close to decisive: unknown and a cheaper feasible tier
    # exists, or a non-customer budget within this band of the recommended price.
    budget_near_band: float = 0.15
    # Affordability stretch over the budget; high when every cheaper tier misses the goal.
    stretch_low: float = 0.10
    stretch_high: float = 0.25
    goal_miss: float = 0.5  # coverage below this = the tier does not serve that goal
    # Ranking weights (step 4).
    w_default: float = 1.0
    w_goal: float = 1.0
    # Conversation pacing.
    max_discovery_turns: dict[str, int] = field(
        default_factory=lambda: {"voice": 5, "whatsapp": 3, "email": 2}
    )
    max_yes_asks: int = 2
    max_objection_answers: int = 2  # answer the same objection at most this often
    eligibility_wait_s: int = 45  # wait this long for the organiser before "pending"
    max_touches: int = 2  # unanswered outbound sales messages; = guard max_unanswered
    followup_delay_s: int = 24 * 3600  # run-clock seconds until the next follow-up
    require_evidence: bool = True  # ask .edu / investor profile before eligibility
    scarcity_ratio: float = 0.9  # registered/capacity at or above = "nearly full" (true data)
    hook_items: int = 2
    goal_relevance: dict[str, dict[str, float]] = field(default_factory=_goal_relevance)
    hook_order: dict[str, list[str]] = field(default_factory=_hook_order)

    def max_discovery(self, channel: str | None) -> int:
        return self.max_discovery_turns.get(channel or "whatsapp", 3)

    @classmethod
    def load(cls, path: str | Path | None) -> Tuning:
        """Defaults, overridden by a JSON file with the same field names (dicts merge)."""
        t = cls()
        if not path:
            return t
        data: dict[str, Any] = json.loads(Path(path).read_text())
        names = {f.name for f in fields(cls)}
        for k, v in data.items():
            if k not in names:
                raise ValueError(f"unknown tuning key {k!r}")
            cur = getattr(t, k)
            setattr(t, k, {**cur, **v} if isinstance(cur, dict) and isinstance(v, dict) else v)
        return t
