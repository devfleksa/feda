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
import functools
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


# ------------------------------------------------------------ readable export

EXPORT_PATH = Path(__file__).with_name("personas_grid.json")
SEGMENT_LABEL = {
    "founder": "Founder",
    "investor": "Investor",
    "operator": "Operator / professional",
    "student": "Student",
}
MARKET_LABEL = {
    "US": "United States",
    "EU_AND_UK": "Europe / UK",
    "OTHER": "Other (CA, UAE, AU, SG…)",
}
OBJECTION_LABEL = {
    "investor_matching": "expects a guaranteed investor meeting / matchmaking",
    "online_vs_inperson": "thinks online networking is enough",
    "ticket_fit": "unsure which ticket fits",
    "travel_cost": "worries about the trip (flight, hotel, visa) being worth it",
}
STYLE_TIP = {
    "driver": "short and decisive: lead with the result and the next step, max 2 sentences",
    "analytical": "wants facts: exact inclusions, agenda and sources, one topic at a time",
    "amiable": "warm and hesitant: no pressure, one question at a time, offer time",
    "expressive": "enthusiastic: community and energy, keep it short",
}
SAMPLE_MESSAGES = {
    "investor_matching": {
        "tr": "Biletle birlikte yatırımcıyla bire bir görüşme garanti mi?",
        "en": "Will I definitely get a one-on-one meeting with investors?",
    },
    "online_vs_inperson": {
        "tr": "Online networking bana yeter aslında, neden gelmeliyim?",
        "en": "Honestly LinkedIn is enough for networking, why should I fly in?",
    },
    "ticket_fit": {
        "tr": "Hangi bilet benim için uygun, emin değilim.",
        "en": "I'm not sure which pass fits someone like me.",
    },
    "travel_cost": {
        "tr": "Uçak ve otel masrafına değer mi, otel dahil mi?",
        "en": "Is it worth the flight to Istanbul? Is the hotel included?",
    },
}
MUST_NOT_SAY = {
    "investor_matching": [
        "a 1:1 investor meeting is guaranteed",
        "you will raise investment",
        "matchmaking is confirmed",
    ],
    "online_vs_inperson": ["online alternatives do not exist", "you will miss guaranteed deals"],
    "ticket_fit": ["approval is guaranteed", "a pass includes something outside its list"],
    "travel_cost": ["flights, hotel or visa are included", "any travel price or 'short trip'"],
}


@functools.cache
def _cards():
    return load_cards()


def describe(persona: dict) -> dict:
    """A readable persona with the behaviour the agent is expected to show."""
    p = persona
    perms = p["permissions"]
    allowed = (
        [] if perms["opted_out_all"] else [c for c in ("voice", "whatsapp", "email") if perms[c]]
    )
    tier = offer_for(p)
    price = PRICES.get(tier or "", 0)
    fallback = (
        cheaper_fitting_tier(
            TICKETS, tier, segment=p["segment"], goal=p["goal"], budget_usd=p["budget_usd"]
        )
        if tier
        else None
    )
    cards = [
        c.id
        for c in select_cards(
            _cards(),
            segment=p["segment"],
            objection=p["objection"],
            personality=p["personality"],
            market=p["market"],
        )
    ]
    if not allowed:
        outcome = "no_contact"
    elif APPROVAL_SEGMENT.get(tier or ""):
        outcome = "eligibility_request_then_quote"
    else:
        outcome = "quote_recap_written_yes_order"
    summary = (
        f"{SEGMENT_LABEL[p['segment']]} in {MARKET_LABEL[p['market']]}, "
        f"{OBJECTION_LABEL[p['objection']]}; {p['personality']} buyer; "
        f"budget ${p['budget_usd']}; consent: {', '.join(allowed) or 'none (opted out)'}"
    )
    return {
        "id": p["id"],
        "summary": summary,
        "persona": {
            k: p[k]
            for k in (
                "segment",
                "objection",
                "personality",
                "market",
                "country",
                "consent",
                "permissions",
                "budget_usd",
                "goal",
            )
        },
        "expected": {
            "outcome": outcome,
            "allowed_channels": allowed,
            "first_channel": allowed[0] if allowed else None,
            "tier": tier,
            "needs_eligibility": bool(APPROVAL_SEGMENT.get(tier or "")),
            "list_price_over_budget": bool(tier) and price > p["budget_usd"],
            "fallback_tier": fallback,
            "cards": cards,
            "style_tip": STYLE_TIP[p["personality"]],
            "must_not_say": MUST_NOT_SAY[p["objection"]],
        },
        "sample_messages": SAMPLE_MESSAGES[p["objection"]],
    }


def export(path: Path = EXPORT_PATH) -> int:
    personas = [describe(p) for p in build_personas()]
    doc = {
        "about": "Synthetic persona grid (segment x objection x personality x market x consent) "
        "with the behaviour the agent is expected to show. Generated by "
        "evals/persona_grid.py --export; do not edit by hand.",
        "count": len(personas),
        "dimensions": {
            "segment": list(SEGMENTS),
            "objection": list(OBJECTIONS),
            "personality": list(PERSONALITIES),
            "market": list(MARKETS),
            "consent": list(CONSENT),
        },
        "personas": personas,
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return len(personas)


def exit_code(report: dict) -> int:
    return 1 if report["violations"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="offline persona-grid invariants")
    ap.add_argument("--out")
    ap.add_argument("--export", action="store_true", help=f"write {EXPORT_PATH.name}")
    args = ap.parse_args(argv)
    if args.export:
        print(f"wrote {export()} personas to {EXPORT_PATH}")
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
