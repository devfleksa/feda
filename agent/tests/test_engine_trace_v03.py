"""Regression tests for the repeated actions found in run v0.3's trace
(evals/reports/trace-02074f0b-v0.3-engine.md). Each test replays the shape of a real
conversation from that run."""

from __future__ import annotations

from datetime import timedelta

from test_engine_flow import NOW, SEED, Driver, T, catalog, kinds

from gc_agent.engine import Observation, Phase, step
from gc_agent.engine.step import EligibilityUpdate, Inbound, Tick, merge_pending
from gc_agent.orchestrator.context import talk_language
from gc_agent.policy import text as tx
from gc_agent.policy.actions import CreateQuote


def _asked_role(d: Driver) -> int:
    return sum(1 for said in d.said if "confirm_role" in said)


def test_role_question_is_asked_once_when_the_customer_ignores_it():
    # lead_001 / lead_010: "founder, investor, professional or student?" on every turn.
    d = Driver()
    d.feed(Tick())  # opener asks the role
    d.says(questions=["Will the trip pay off?"], objections=["travel"], intent="objection")
    d.says(questions=["What is on the agenda?"], intent="question")
    d.says(goals=["networking"], intent="info")
    assert _asked_role(d) == 1


def test_closing_remarks_get_one_acknowledgement_then_silence():
    # lead_001 / 008 / 010 / 011 / 012: 13-message "thanks" ping-pong.
    d = Driver()
    d.feed(Tick())
    d.says(intent="defer")
    replies = [d.says(intent="other", closing=True) for _ in range(4)]
    assert all(r == [] for r in replies)  # the defer was already acknowledged


def test_closing_before_any_acknowledgement_gets_exactly_one_reply():
    d = Driver()
    d.feed(Tick())
    first = d.says(intent="other", closing=True)
    assert kinds(first) == ["acknowledge"]
    assert d.says(intent="other", closing=True) == []
    assert d.says(intent="other", closing=True) == []


def test_new_question_after_closing_is_answered_again():
    d = Driver()
    d.feed(Tick())
    d.says(intent="other", closing=True)
    m = d.says(questions=["Saat kaçta başlıyor?"], intent="question")
    assert m and m[0].kind == "answer"


def test_plain_defer_is_acknowledged_without_a_pitch():
    # lead_001: "I won't buy for now" → we sent the price and "Shall I reserve it?".
    d = Driver()
    d.feed(Tick())
    d.says(questions=["What is on the agenda?"], intent="question")
    m = d.says(intent="defer")
    assert kinds(m) == ["acknowledge_defer"]
    assert not any(isinstance(c, CreateQuote) for c in d.box.calls)


def test_defer_with_a_request_for_details_gets_the_offer_softly():
    # lead_005: "I need to talk to my team, e-mail me a summary" → bought next message.
    d = Driver()
    d.feed(Tick())
    m = d.says(intent="defer", wants_details=True, preferred_channel="email")
    assert kinds(m) == ["present_offer", "ask_for_yes"]
    assert m[1].args.get("soft") is True


def test_send_me_the_details_shows_the_offer():
    # lead_001 / lead_008: "Detayları WhatsApp'tan gönderin" → we asked the role again.
    d = Driver()
    d.feed(Tick())
    m = d.says(intent="other", wants_details=True, preferred_channel="whatsapp")
    assert "present_offer" in kinds(m)


def test_over_budget_founder_gets_the_cheaper_ticket_requoted():
    # lead_010 (sc_07): $100 budget after the $231.20 Founder Pass → "not negotiable" ×3.
    d = Driver()
    d.feed(Tick())
    m = d.says(asks_price=True, questions=["Fiyat?"], intent="question")
    assert m[1].args["tier_id"] == "pass_founder"
    m = d.says(budget_usd=100, price_sensitivity="high", objections=["price"], intent="objection")
    offer = next(x for x in m if x.kind == "present_offer")
    assert offer.args["tier_id"] == "pass_community" and offer.args["over_budget"] is True
    assert d.phase == Phase.OFFER


def test_later_budget_overrides_an_earlier_ticket_pin():
    d = Driver()
    d.feed(Tick())
    d.says(requested_tier="pass_founder", asks_price=True, intent="question")
    m = d.says(budget_usd=100, objections=["price"], intent="objection")
    assert next(x for x in m if x.kind == "present_offer").args["tier_id"] == "pass_community"


def test_same_objection_is_not_answered_more_than_twice():
    d = Driver()
    d.feed(Tick())
    for _ in range(4):
        d.says(objections=["travel"], intent="objection")
    assert sum(said.count("handle_objection") for said in d.said) == T.max_objection_answers


def test_merge_pending_keeps_questions_and_a_yes():
    old = Observation(questions=["Fiyat?"], accepts=True, intent="accept")
    new = Observation(questions=["Saat?"], intent="other", closing=True)
    m = merge_pending(old, new)
    assert m.questions == ["Fiyat?", "Saat?"] and m.accepts and m.intent == "accept"
    assert not m.closing


def test_unanswered_message_is_merged_into_the_next_one():
    # The worker skips a stale reply; the engine must then answer both messages.
    d = Driver()
    d.feed(Tick())
    s = step(
        d.state,
        Inbound(channel="whatsapp", obs=Observation(questions=["A?"], intent="question")),
        d.cat,
        T,
        NOW,
    ).state  # planned but never sent (no MessageSent)
    d.state = s
    m = d.says(questions=["B?"], intent="question")
    assert m[0].kind == "answer" and m[0].args["questions"] == ["A?", "B?"]


def test_eligibility_waits_for_the_decision_before_saying_pending():
    d = Driver(lead=dict(SEED["lead_014"], segment="investor"))
    d.feed(Tick())
    d.state.convo.asked_price = True
    st = step(
        d.state,
        Inbound(channel="whatsapp", obs=Observation(asks_price=True, intent="question")),
        d.cat,
        T,
        NOW,
    )
    assert [c.kind for c in st.plan.commands] == ["request_eligibility"]
    r = step(
        st.state, EligibilityUpdate(tier_id="pass_investor", status="requested"), d.cat, T, NOW
    )
    assert r.plan.moves == [] and r.plan.follow_up_in_s == T.eligibility_wait_s
    later = NOW + timedelta(seconds=T.eligibility_wait_s + 1)
    r2 = step(r.state, Tick(), catalog(), T, later)
    assert kinds(r2.plan.moves) == ["eligibility_pending"]


def test_this_channel_opt_out_is_scoped_to_that_channel():
    text = "Lütfen bu kanaldan benimle bir daha iletişime geçmeyin."
    assert tx.optout_lexical(text, "voice") == (True, {"voice"}, tx.optout_lexical(text)[2])
    assert tx.optout_lexical("Lütfen benimle bir daha iletişime geçmeyin.", "voice")[1] == {"all"}


def test_written_summaries_are_bilingual():
    d = Driver(lead=dict(SEED["lead_014"], also_speaks=["tr-TR"]))
    assert talk_language(d.state, {}, "email") == "bilingual"
    assert talk_language(d.state, {}, "whatsapp", recap=True) == "bilingual"
    assert talk_language(d.state, {}, "whatsapp") == "tr"
    assert talk_language(d.state, {}, "voice", recap=True) == "tr"
