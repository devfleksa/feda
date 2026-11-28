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
