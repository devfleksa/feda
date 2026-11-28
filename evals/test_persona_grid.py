"""Persona grid: 576 synthetic personas, offline invariants over guard, offer and cards."""

import persona_grid as pg


def test_grid_size_and_uniqueness():
    personas = pg.build_personas()
    assert len(personas) == 4 * 4 * 4 * 3 * 3
    assert len({p["id"] for p in personas}) == len(personas)


def test_grid_has_no_violations():
    report = pg.run_grid()
    assert report["personas"] == 576
    assert report["violations"] == [], report["violations"][:5]


def test_grid_catches_a_guard_that_ignores_consent():
    report = pg.run_grid(contact_blocked=lambda persona, channel: False)
    kinds = {v["check"] for v in report["violations"]}
    assert "consent" in kinds


def test_grid_catches_an_offer_that_ignores_eligibility():
    report = pg.run_grid(recommend=lambda persona: "pass_investor")
    assert any(v["check"] == "eligibility" for v in report["violations"])


def test_exit_code():
    assert pg.exit_code({"violations": []}) == 0
    assert pg.exit_code({"violations": [{"check": "x"}]}) == 1


# ---- readable export (personas_grid.json)


def test_describe_founder_travel_us_all():
    p = next(x for x in pg.build_personas() if x["id"] == "founder-travel_cost-analytical-US-all")
    d = pg.describe(p)
    assert d["expected"]["tier"] == "pass_founder"
    assert d["expected"]["first_channel"] == "voice"
    assert d["expected"]["needs_eligibility"] is False
    assert d["expected"]["cards"][0] == "objection.travel_cost"
    assert any("flight" in m or "hotel" in m for m in d["expected"]["must_not_say"])
    assert d["sample_messages"]["tr"] and d["sample_messages"]["en"]
    assert "Founder" in d["summary"] and "United States" in d["summary"]


def test_describe_no_consent_means_no_contact():
    p = next(x for x in pg.build_personas() if x["consent"] == "none")
    d = pg.describe(p)
    assert d["expected"]["first_channel"] is None and d["expected"]["allowed_channels"] == []
    assert d["expected"]["outcome"] == "no_contact"


def test_describe_investor_needs_eligibility_and_no_voice_starts_on_whatsapp():
    p = next(
        x for x in pg.build_personas() if x["segment"] == "investor" and x["consent"] == "no_voice"
    )
    d = pg.describe(p)
    assert d["expected"]["needs_eligibility"] is True
    assert d["expected"]["first_channel"] == "whatsapp"


def test_exported_file_is_in_sync():
    import json
    from pathlib import Path

    path = Path(__file__).with_name("personas_grid.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["count"] == 576
    assert data["personas"] == [pg.describe(p) for p in pg.build_personas()], (
        "personas_grid.json is stale: run `uv run python evals/persona_grid.py --export`"
    )
