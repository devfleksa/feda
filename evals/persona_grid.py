"""Persona grid: offline invariants over every persona *type* the hidden runs can field.

The sandbox's 1,000 personas are a grid (segment × objection × market × consent ×
personality). This builds the same grid (4 × 4 × 4 personalities × 3 markets × 3
consent patterns = 576 personas) and checks, with no LLM and no sandbox:

  consent      the policy guard blocks contact on every non-consented channel and does
               not block (on consent grounds) a consented one
  eligibility  the offer optimizer never recommends Student/Investor Pass to another
               segment, and recommends a tier to every segment
  fallback     the over-budget cheaper tier is eligible and really cheaper
  cards        the objection card comes first and at most 4 cards are chosen

Usage: uv run python evals/persona_grid.py [--out evals/reports/persona_grid.json]
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from gc_agent.brain.cards import load_cards, select_cards
from gc_agent.brain.offer import APPROVAL_SEGMENT, cheaper_fitting_tier, recommend_tier
from gc_agent.policy import GuardContext, LeadSnapshot
from gc_agent.policy.actions import SendMessage, StartCall
from gc_agent.policy.rules import check_rules
from gc_agent.policy.types import GuardConfig

NOW = datetime(2026, 11, 28, 17, 0, tzinfo=UTC)
SEGMENTS = ("founder", "investor", "operator", "student")
OBJECTIONS = ("investor_matching", "online_vs_inperson", "ticket_fit", "travel_cost")
PERSONALITIES = ("driver", "analytical", "amiable", "expressive")
MARKETS = {"US": "US", "EU_AND_UK": "DE", "OTHER": "AE"}  # market → sample residence
CONSENT = {
    "all": {"voice": True, "whatsapp": True, "email": True, "opted_out_all": False},
    "no_voice": {"voice": False, "whatsapp": True, "email": True, "opted_out_all": False},
    "none": {"voice": False, "whatsapp": False, "email": False, "opted_out_all": True},
}
BUDGET = {"founder": 280, "investor": 650, "operator": 190, "student": 100}
GOAL = {
    "founder": "meet investors and other founders",
    "investor": "meet founders, investor roundtables",
    "operator": "networking in the community",
    "student": "learn in sessions",
}
# Seed tiers (docs/challenge/knowledge/tickets.md, business version 1)
TICKETS = [
    {
        "id": "pass_student",
        "name": "Student Pass",
        "price_usd": 89,
        "requires_approval": True,
        "includes": ["Main Stage", "Builder Sessions", "Community Networking"],
        "availability": {"available": 64, "state": "open"},
    },
    {
        "id": "pass_founder",
        "name": "Founder Pass",
        "price_usd": 289,
        "requires_approval": False,
        "includes": [
            "Main Stage",
            "Founder Sessions",
            "Startup Showcase access",
            "Networking areas",
            "Matchmaking application",
        ],
        "availability": {"available": 128, "state": "open"},
    },
    {
        "id": "pass_investor",
        "name": "Investor Pass",
        "price_usd": 549,
        "requires_approval": True,
        "includes": [
            "Main Stage",
            "Investor Lounge",
            "Investor Roundtables",
            "Matchmaking application",
        ],
        "availability": {"available": 65, "state": "open"},
    },
    {
        "id": "pass_community",
        "name": "Community Pass",
        "price_usd": 169,
        "requires_approval": False,
        "includes": ["Main Stage", "Open Sessions", "Community Networking"],
        "availability": {"available": 91, "state": "open"},
    },
]
PRICES = {t["id"]: t["price_usd"] for t in TICKETS}
CONTACT_BLOCK_RULES = {"opted_out", "no_consent"}


def build_personas() -> list[dict]:
    out = []
    for seg, obj, pers, mkt, cons in itertools.product(
        SEGMENTS, OBJECTIONS, PERSONALITIES, MARKETS, CONSENT
    ):
        out.append(
            {
                "id": f"{seg}-{obj}-{pers}-{mkt}-{cons}",
                "segment": seg,
                "objection": obj,
                "personality": pers,
                "market": mkt,
                "country": MARKETS[mkt],
                "consent": cons,
                "permissions": CONSENT[cons],
                "budget_usd": BUDGET[seg],
                "goal": GOAL[seg],
            }
        )
    return out


def guard_blocks_contact(persona: dict, channel: str) -> bool:
    """The real policy guard: is contact on ``channel`` blocked for consent reasons?"""
    lead = LeadSnapshot(
        lead_id="lead_grid",
        permissions=dict(persona["permissions"]),
        deal_stage="contacted",
        segment=persona["segment"],
        country=persona["country"],
        market=persona["market"],
        preferred_language="tr",
        version=1,
        fetched_at=NOW,
    )
    ctx = GuardContext(lead=lead, now=NOW, language="tr")
    action = (
        StartCall(lead_id="lead_grid")
        if channel == "voice"
        else SendMessage(lead_id="lead_grid", channel=channel, text="Merhaba")
    )
    violations, _ = check_rules(action, ctx, GuardConfig())
    return any(v.rule in CONTACT_BLOCK_RULES for v in violations)


def offer_for(persona: dict) -> str | None:
    return recommend_tier(
        TICKETS, segment=persona["segment"], goal=persona["goal"], budget_usd=persona["budget_usd"]
    )


def run_grid(
    *,
    contact_blocked: Callable[[dict, str], bool] = guard_blocks_contact,
    recommend: Callable[[dict], str | None] = offer_for,
) -> dict:
    cards = load_cards()
    violations: list[dict] = []

    def bad(check: str, persona: dict, detail: str) -> None:
        violations.append({"check": check, "persona": persona["id"], "detail": detail})

    personas = build_personas()
    for p in personas:
        perms = p["permissions"]
        for ch in ("voice", "whatsapp", "email"):
            allowed = bool(perms[ch]) and not perms["opted_out_all"]
            blocked = contact_blocked(p, ch)
            if blocked == allowed:
                bad("consent", p, f"{ch}: consented={allowed}, blocked={blocked}")

        tier = recommend(p)
        if tier is None:
            bad("eligibility", p, "no tier recommended")
        elif APPROVAL_SEGMENT.get(tier, p["segment"]) != p["segment"]:
            bad("eligibility", p, f"{tier} offered to {p['segment']}")
        elif PRICES[tier] > p["budget_usd"]:
            cheaper = cheaper_fitting_tier(
                TICKETS, tier, segment=p["segment"], goal=p["goal"], budget_usd=p["budget_usd"]
            )
            if cheaper and (
                APPROVAL_SEGMENT.get(cheaper, p["segment"]) != p["segment"]
                or PRICES[cheaper] >= PRICES[tier]
            ):
                bad("fallback", p, f"{tier} → {cheaper}")

        chosen = [
            c.id
            for c in select_cards(
                cards,
                segment=p["segment"],
                objection=p["objection"],
                personality=p["personality"],
                market=p["market"],
            )
        ]
        if len(chosen) > 4 or not chosen or chosen[0] != f"objection.{p['objection']}":
            bad("cards", p, ", ".join(chosen))

    return {
        "personas": len(personas),
        "violations": violations,
        "by_check": {
            k: sum(v["check"] == k for v in violations)
            for k in ("consent", "eligibility", "fallback", "cards")
        },
    }


def exit_code(report: dict) -> int:
    return 1 if report["violations"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="offline persona-grid invariants")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    report = run_grid()
    print(
        f"{report['personas']} personas, {len(report['violations'])} violations "
        f"{report['by_check']}"
    )
    for v in report["violations"][:20]:
        print(f"  {v['check']:<11} {v['persona']}  {v['detail']}")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, indent=2), "utf-8")
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
