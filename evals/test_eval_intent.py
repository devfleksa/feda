"""Intent eval harness: dataset sanity, scoring, exit code, and the opt-out baseline."""

from pathlib import Path

import eval_intent as ev

CASES = Path(__file__).with_name("intent_cases.jsonl")


def test_dataset_is_large_and_well_formed():
    cases = ev.load_cases(CASES)
    assert len(cases) >= 50
    assert len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        assert c["expected_intent"] in ev.INTENTS, c["id"]
        assert set(c["expected_opt_out"]) <= {"all", "voice", "whatsapp", "email"}, c["id"]
        assert c["expected_language"] in {"tr", "en", "mixed"}, c["id"]


def test_dataset_covers_the_risky_classes():
    cases = ev.load_cases(CASES)
    tags = {t for c in cases for t in c.get("tags", [])}
    assert {
        "conditional_yes",
        "yes_plus_optout",
        "guarantee",
        "vague",
        "role_inversion",
        "code_switch",
        "discount",
    } <= tags
    assert sum(c["expected_intent"] == "accept" for c in cases) >= 6
    assert sum(bool(c["expected_opt_out"]) for c in cases) >= 8


def test_score_accept_precision_and_optout_recall():
    cases = [
        {"id": "a", "expected_intent": "accept", "expected_opt_out": [], "expected_language": "tr"},
        {"id": "b", "expected_intent": "maybe", "expected_opt_out": [], "expected_language": "en"},
        {
            "id": "c",
            "expected_intent": "opt_out",
            "expected_opt_out": ["all"],
            "expected_language": "en",
        },
    ]
    preds = {
        "a": {"intent": "accept", "opt_out_channels": []},
        "b": {"intent": "accept", "opt_out_channels": []},  # false yes
        "c": {"intent": "maybe", "opt_out_channels": []},  # missed opt-out
    }
    r = ev.score(cases, preds)
    assert r["accept_precision"] == 0.5
    assert r["optout_recall"] == 0.0
    assert ev.exit_code(r) == 1
    assert {f["id"] for f in r["failures"]} == {"b", "c"}


def test_perfect_run_exits_zero():
    cases = [
        {"id": "a", "expected_intent": "accept", "expected_opt_out": [], "expected_language": "tr"}
    ]
    r = ev.score(cases, {"a": {"intent": "accept", "opt_out_channels": [], "language": "tr"}})
    assert ev.exit_code(r) == 0 and r["language_accuracy"] == 1.0


def test_optout_only_classifier_is_scored_on_optout_only():
    cases = [
        {"id": "a", "expected_intent": "accept", "expected_opt_out": [], "expected_language": "tr"}
    ]
    r = ev.score(cases, {"a": {"intent": None, "opt_out_channels": []}})
    assert r["accept_precision"] is None and ev.exit_code(r) == 0


def test_baseline_lexical_optout_on_dataset():
    cases = ev.load_cases(CASES)
    preds = {c["id"]: ev.baseline_optout(c) for c in cases}
    r = ev.score(cases, preds)
    assert r["optout_recall"] is not None  # numbers are reported, not asserted


# ---- final-review fixes I5, I6


def test_classifier_that_never_accepts_fails_the_gate():
    cases = [
        {"id": "a", "expected_intent": "accept", "expected_opt_out": [], "expected_language": "tr"},
        {"id": "b", "expected_intent": "maybe", "expected_opt_out": [], "expected_language": "tr"},
    ]
    preds = {k: {"intent": "maybe", "opt_out_channels": []} for k in ("a", "b")}
    r = ev.score(cases, preds)
    assert r["accept_recall"] == 0.0 and ev.exit_code(r) == 1


def test_overbroad_optout_scope_is_reported():
    cases = [
        {
            "id": "a",
            "expected_intent": "accept",
            "expected_opt_out": ["whatsapp"],
            "expected_language": "tr",
        }
    ]
    for got in (["whatsapp", "email"], ["all"]):
        r = ev.score(cases, {"a": {"intent": None, "opt_out_channels": got}})
        assert r["optout_scope_precision"] == 0.0
        assert any(f["reason"] == "overbroad_optout" for f in r["failures"])
    r = ev.score(cases, {"a": {"intent": None, "opt_out_channels": ["whatsapp"]}})
    assert r["optout_scope_precision"] == 1.0
