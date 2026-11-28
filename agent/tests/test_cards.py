"""Playbook cards: loading, selection per persona, and grounded rendering."""

from pathlib import Path

import pytest

from gc_agent.brain.cards import (
    CARDS_DIR,
    load_cards,
    normalize_objection,
    normalize_personality,
    normalize_segment,
    render_cards,
    select_cards,
)

KB = {
    "event": {
        "name": "Girişimciler Global Connect 2027",
        "start_date": "2027-05-15",
        "end_date": "2027-05-16",
        "location": "Istanbul",
        "not_guaranteed": ["1:1 investor meeting", "raising investment"],
    },
    "faq": [{"question": f"Q{i}", "answer": f"A{i}"} for i in range(1, 13)],
    "agenda": [
        {"id": "s1", "title": "Investor-Founder Matchmaking Window", "day": "2027-05-15"},
        {"id": "s2", "title": "Cross-Border Fundraising 101", "day": "2027-05-16"},
    ],
    "tickets": [
        {
            "id": "pass_founder",
            "name": "Founder Pass",
            "price_usd": 289,
            "includes": ["Main Stage", "Matchmaking application"],
            "excludes": ["Guaranteed 1:1 investor meeting"],
        }
    ],
}


@pytest.fixture(scope="module")
def cards():
    return load_cards(CARDS_DIR)


def test_cards_load_all_15(cards):
    assert len(cards) == 15
    assert all(c.facts and c.angle for c in cards.values())


@pytest.mark.parametrize(
    "raw,key",
    [
        ("Yatırımcı eşleşme beklentisi", "investor_matching"),
        ("Değer ↔ online networking", "online_vs_inperson"),
        ("Bilet uygunluğu", "ticket_fit"),
        ("Seyahat gerekçesi", "travel_cost"),
        ("travel cost from the US", "travel_cost"),
        (None, None),
        ("something else", None),
    ],
)
def test_normalize_objection(raw, key):
    assert normalize_objection(raw) == key


@pytest.mark.parametrize(
    "raw,key",
    [
        ("Kurucu", "founder"),
        ("Yatırımcı", "investor"),
        ("Operatör", "operator"),
        ("Öğrenci", "student"),
        ("founder", "founder"),
        (None, None),
    ],
)
def test_normalize_segment(raw, key):
    assert normalize_segment(raw) == key


def test_normalize_personality_unknown_values():
    assert normalize_personality("Analytical") == "analytical"
    assert normalize_personality("Big Five: open") is None


def test_select_cards_order_and_cap(cards):
    ids = [
        c.id
        for c in select_cards(
            cards,
            segment="Kurucu",
            objection="Seyahat gerekçesi",
            personality="analytical",
            market="US",
        )
    ]
    assert ids == ["objection.travel_cost", "segment.founder", "style.analytical", "market.us"]


def test_guarantee_question_forces_investor_card_first(cards):
    ids = [
        c.id
        for c in select_cards(
            cards, segment="founder", objection="travel_cost", asks_guarantee=True
        )
    ]
    assert ids[0] == "objection.investor_matching"
    assert len(ids) <= 4


def test_unknown_persona_gets_no_style_or_market(cards):
    ids = [c.id for c in select_cards(cards, segment="student")]
    assert ids == ["segment.student"]


@pytest.mark.parametrize(
    "market,card",
    [
        ("EU_AND_UK", "market.eu_uk"),
        ("EU+UK", "market.eu_uk"),
        ("OTHER", "market.other"),
        ("Diğer", "market.other"),
    ],
)
def test_market_mapping(cards, market, card):
    assert [c.id for c in select_cards(cards, market=market)] == [card]


def test_render_expands_fact_ids_with_sources(cards):
    text, missing = render_cards([cards["objection.investor_matching"]], KB)
    assert "[faq:2] Q2 A2" in text
    assert "[agenda:matchmaking]" in text and "Investor-Founder Matchmaking Window" in text
    assert "[tier:pass_founder.excludes]" in text and "Guaranteed 1:1 investor meeting" in text
    assert "NEVER" in text


def test_render_reports_unresolvable_fact_ids(cards):
    _, missing = render_cards([cards["objection.investor_matching"]], {"faq": []})
    assert "faq:2" in missing


def test_render_respects_max_chars(cards):
    text, _ = render_cards(list(cards.values()), KB, max_chars=500)
    assert len(text) <= 500


def test_cards_never_contain_hardcoded_prices():
    for p in Path(CARDS_DIR).glob("*.md"):
        assert "$" not in p.read_text(encoding="utf-8"), p.name


# ---- final-review fixes (I2, I3, I4)


def test_rendered_cards_never_carry_prices_even_from_faq(cards):
    kb = dict(
        KB,
        faq=[
            {"question": f"Q{i}", "answer": "List $289; $231.20 with EARLY20"} for i in range(1, 13)
        ],
    )
    text, missing = render_cards(list(cards.values()), kb, max_chars=100_000)
    assert "$" not in text and "231" not in text
    assert any(m.startswith("priced:") for m in missing)


def test_founder_card_does_not_cite_the_priced_faq(cards):
    assert "faq:1" not in cards["segment.founder"].facts


def test_truncation_drops_whole_low_priority_cards_and_keeps_never_lines(cards):
    chosen = select_cards(
        cards,
        segment="founder",
        objection="travel_cost",
        personality="analytical",
        market="US",
        asks_guarantee=True,
    )
    text, missing = render_cards(chosen, KB, max_chars=900)
    kept = [c.id for c in chosen if f"## {c.id}" in text]
    assert kept == [c.id for c in chosen][: len(kept)] and kept
    for cid in kept:
        block = text.split(f"## {cid}")[1].split("\n## ")[0]
        if cards[cid].never_say:
            assert "NEVER say" in block
    dropped = [m for m in missing if m.startswith("dropped:")]
    assert dropped == [f"dropped:{c.id}" for c in chosen[len(kept) :]]


def test_agenda_sessions_filtered_by_tier_access(cards):
    kb = dict(
        KB,
        agenda=[
            {"title": "Founder Office Hours", "day": "2027-05-16", "tiers": ["Founder"]},
            {
                "title": "AI Product Showcase",
                "day": "2027-05-15",
                "tiers": ["Student", "Founder", "Investor", "Community"],
            },
        ],
    )
    text, _ = render_cards([cards["objection.online_vs_inperson"]], kb, tier_id="pass_student")
    assert "AI Product Showcase" in text and "Office Hours" not in text
    text, _ = render_cards([cards["objection.online_vs_inperson"]], kb, tier_id="pass_founder")
    assert "Founder Office Hours" in text and "access: Founder" in text
