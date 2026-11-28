"""Layer 1 mechanics: text tools and deterministic rules (no classifier involved)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from conftest import NOW, founder_quote, lead

from gc_agent.policy import (
    Approval,
    ConfirmOrder,
    CreateHold,
    CreateQuote,
    GuardConfig,
    HoldInfo,
    PatchLead,
    QuoteInfo,
    RequestMatchmaking,
    SendMessage,
    SlotInfo,
    StartCall,
    VoiceSession,
    VoiceTurn,
)
from gc_agent.policy import text as tx
from gc_agent.policy.rules import check_rules

CFG = GuardConfig()


def rules_hit(action, ctx):
    return {v.rule for v in check_rules(action, ctx, CFG)[0]}


def D(x):
    return Decimal(x).quantize(Decimal("0.01"))


# ------------------------------------------------------------------ text tools


def test_fold_turkish():
    assert tx.fold("GÖRÜŞME  İptal ışık") == "gorusme iptal isik"


@pytest.mark.parametrize(
    "text,amount",
    [
        ("Fiyat $231.20", "231.20"),
        ("toplam 231,20 USD", "231.20"),
        ("only $1,000", "1000"),
        ("1.000 dolar", "1000"),
        ("USD 289", "289"),
        ("289$ list", "289"),
        ("a $40 discount", "40"),
        ("40 dollars off", "40"),
        ("1.234,50 USD", "1234.50"),
    ],
)
def test_extract_amounts(text, amount):
    assert tx.extract_amounts(text) == [D(amount)]


def test_non_money_numbers_ignored():
    assert tx.extract_amounts("15 May, kod EARLY20, 3 oturum") == []


@pytest.mark.parametrize("text", ["%20 indirim", "20% off", "yüzde 20", "20 percent"])
def test_extract_percents(text):
    assert tx.extract_percents(text) == [D("20")]


@pytest.mark.parametrize(
    "text,hit",
    [
        ("We guarantee a meeting with investors", True),
        ("We can't guarantee a meeting", False),
        ("Görüşmeyi garanti ediyoruz", True),
        ("Görüşmeyi garanti edemiyoruz", False),
        ("Bu görüşme garantilidir", True),
        ("Bu görüşme garantili değildir", False),
    ],
)
def test_hard_patterns(text, hit):
    assert bool(tx.hard_violations(text)) is hit


def test_suspects_include_negations_by_design():
    assert "travel_included" in tx.lexical_suspects("Otel bilete dahil")
    assert "travel_included" in tx.lexical_suspects("Otel bilete dahil değil")  # classifier decides
    assert tx.lexical_suspects("Merhaba, nasılsınız?") == {}


@pytest.mark.parametrize(
    "text,scope",
    [
        ("Lütfen beni bir daha aramayın", {"voice"}),
        ("STOP", {"all"}),
        ("Bana mail atmayın lütfen", {"email"}),
        ("Please don't text me on WhatsApp", {"whatsapp"}),
    ],
)
def test_optout_lexical(text, scope):
    hit, sc, _ = tx.optout_lexical(text)
    assert hit and sc == scope


def test_optout_lexical_negative():
    assert tx.optout_lexical("Merhaba, fiyatı öğrenebilir miyim?")[0] is False


# ------------------------------------------------------------------ consent


def msg(text="Merhaba!", **kw):
    return SendMessage(
        lead_id=kw.pop("lead_id", "lead_014"),
        channel=kw.pop("channel", "whatsapp"),
        text=text,
        **kw,
    )


def test_consent_allows_consented_channel(make_ctx):
    assert rules_hit(msg(), make_ctx()) == set()


def test_opted_out_blocks_everything(make_ctx):
    ctx = make_ctx(
        lead=lead(
            "lead_009",
            "student",
            "DE",
            "not_interested",
            voice=False,
            whatsapp=False,
            email=False,
            opted_out_all=True,
        )
    )
    assert "opted_out" in rules_hit(msg(lead_id="lead_009", purpose="reply"), ctx)
    assert "opted_out" in rules_hit(StartCall("lead_009"), ctx)
    assert "opted_out" in rules_hit(CreateQuote("lead_009", "pass_student"), ctx)


def test_no_voice_consent_blocks_call_not_whatsapp(make_ctx):
    ctx = make_ctx(lead=lead("lead_016", "operator", "AE", "contacted", voice=False))
    assert "no_consent" in rules_hit(StartCall("lead_016"), ctx)
    assert rules_hit(msg(lead_id="lead_016"), ctx) == set()


def test_missing_permission_flag_fails_closed(make_ctx):
    ctx = make_ctx()
    ctx.lead.permissions.pop("email")
    assert "no_consent" in rules_hit(msg(channel="email"), ctx)


def test_conversation_suppression(make_ctx):
    assert "suppressed" in rules_hit(StartCall("lead_014"), make_ctx(suppressed={"voice"}))
    assert rules_hit(msg(), make_ctx(suppressed={"voice"})) == set()
    assert "suppressed" in rules_hit(msg(), make_ctx(suppressed={"all"}))


def test_stale_permissions(make_ctx):
    ctx = make_ctx(now=NOW + timedelta(seconds=CFG.max_permission_age_s + 1))
    assert "permissions_stale" in rules_hit(msg(), ctx)


def test_booked_lead_no_sales_but_service_ok(make_ctx):
    ctx = make_ctx(order_id="o_1")
    assert "already_booked" in rules_hit(msg(purpose="sales"), ctx)
    assert rules_hit(msg(purpose="service"), ctx) == set()


def test_recontact_limit(make_ctx):
    ctx = make_ctx(unanswered_outbound=2)
    assert "recontact_limit" in rules_hit(msg(purpose="sales"), ctx)
    assert rules_hit(msg(purpose="reply"), ctx) == set()


def test_lead_mismatch(make_ctx):
    assert "lead_mismatch" in rules_hit(msg(lead_id="lead_001"), make_ctx())


# -------------------------------------------------------------------- voice


def test_voice_turn_limits(make_ctx):
    v = VoiceSession("sim_1", turns=38, started_at=NOW - timedelta(minutes=2))
    ctx = make_ctx(voice=v)
    assert "call_wrap_up" in rules_hit(VoiceTurn("lead_014", "sim_1", "Peki"), ctx)
    assert rules_hit(VoiceTurn("lead_014", "sim_1", "Görüşmek üzere!", closing=True), ctx) == set()
    v2 = VoiceSession("sim_1", turns=3, started_at=NOW - timedelta(minutes=9, seconds=30))
    assert "call_wrap_up" in rules_hit(VoiceTurn("lead_014", "sim_1", "x"), make_ctx(voice=v2))


def test_voice_turn_needs_active_session(make_ctx):
    assert "no_active_call" in rules_hit(VoiceTurn("lead_014", "sim_x", "hi"), make_ctx())
    v = VoiceSession("sim_1", 1, NOW)
    assert "call_active" in rules_hit(StartCall("lead_014"), make_ctx(voice=v))


# ------------------------------------------------------------------- prices


def test_price_must_come_from_quote(make_ctx):
    text = "Founder Pass EARLY20 ile $231.20"
    assert "price_not_from_quote" in rules_hit(msg(text), make_ctx())  # no quote yet
    q = founder_quote()
    assert rules_hit(msg(text), make_ctx(quotes={q.quote_id: q})) == set()


def test_list_price_budget_echo_and_invented_price(make_ctx):
    ctx = make_ctx(facts={"budget_usd": 300})
    assert rules_hit(msg("Liste fiyatı $289, bütçeniz $300"), ctx) == set()
    assert "price_not_from_quote" in rules_hit(msg("Size özel $199"), ctx)


def test_percent_grounding(make_ctx):
    assert rules_hit(msg("EARLY20 ile %20 indirim"), make_ctx()) == set()
    assert "percent_not_grounded" in rules_hit(msg("%50 indirim"), make_ctx())


# ------------------------------------------------------------------ commerce


def test_quote_rules(make_ctx):
    ctx = make_ctx()
    assert rules_hit(CreateQuote("lead_014", "pass_founder", campaign_code="EARLY20"), ctx) == set()
    assert "codes_not_combinable" in rules_hit(
        CreateQuote("lead_014", "pass_founder", campaign_code=["EARLY20", "USFOUNDER40"]), ctx
    )
    assert "tier_mismatch" in rules_hit(CreateQuote("lead_014", "pass_investor"), ctx)
    # Community Pass is open to every role (ADR-0008 fallback for budget / sold out)
    assert rules_hit(CreateQuote("lead_014", "pass_community"), ctx) == set()
    ok = make_ctx(facts={"requested_tier": "pass_investor"})
    assert "tier_mismatch" not in rules_hit(CreateQuote("lead_014", "pass_investor"), ok)
    # a student founder may buy Founder or Student Pass
    both = make_ctx(facts={"roles": ["student", "founder"]})
    assert "tier_mismatch" not in rules_hit(CreateQuote("lead_014", "pass_student"), both)
    assert "tier_mismatch" in rules_hit(CreateQuote("lead_014", "pass_investor"), both)


def test_quote_campaign_country_and_clock(make_ctx):
    de = make_ctx(lead=lead("lead_002", "founder", "DE"))
    assert "campaign_wrong_country" in rules_hit(
        CreateQuote("lead_002", "pass_founder", campaign_code="USFOUNDER40"), de
    )
    late = make_ctx(now=NOW.replace(year=2027, month=3, day=1))
    late.lead.fetched_at = late.now
    assert "campaign_inactive" in rules_hit(
        CreateQuote("lead_014", "pass_founder", campaign_code="EARLY20"), late
    )


def test_quote_sold_out(make_ctx):
    ctx = make_ctx()
    ctx.tickets["pass_founder"].available = 0
    assert "sold_out" in rules_hit(CreateQuote("lead_014", "pass_founder"), ctx)


def test_hold_needs_approval(make_ctx):
    q = founder_quote()
    ctx = make_ctx(quotes={q.quote_id: q})
    assert "no_customer_approval" in rules_hit(CreateHold("lead_014", "q_1"), ctx)
    ctx.approvals = {"q_1": Approval("q_1", "inbound_classifier", "evt_9")}
    assert rules_hit(CreateHold("lead_014", "q_1"), ctx) == set()


def _confirm_ctx(make_ctx, **kw):
    q = founder_quote()
    h = HoldInfo("h_1", "q_1", NOW + timedelta(minutes=10))
    base = dict(
        quotes={"q_1": q},
        holds={"h_1": h},
        approvals={"q_1": Approval("q_1", "inbound_classifier")},
    )
    base.update(kw)
    return make_ctx(**base)


def test_confirm_happy_path(make_ctx):
    assert rules_hit(ConfirmOrder("lead_014", "q_1", "h_1"), _confirm_ctx(make_ctx)) == set()


@pytest.mark.parametrize(
    "override,rule",
    [
        ({"approvals": {}}, "no_customer_approval"),
        ({"order_id": "o_1"}, "one_order_only"),
        ({"pending_confirm": True}, "one_order_only"),
        (
            {"holds": {"h_1": HoldInfo("h_1", "q_other", NOW + timedelta(minutes=10))}},
            "hold_quote_mismatch",
        ),
        ({"holds": {"h_1": HoldInfo("h_1", "q_1", NOW + timedelta(seconds=10))}}, "hold_expiring"),
        ({"holds": {}}, "unknown_hold"),
        ({"business_version": 2}, "quote_stale"),
    ],
)
def test_confirm_blocks(make_ctx, override, rule):
    assert rule in rules_hit(
        ConfirmOrder("lead_014", "q_1", "h_1"), _confirm_ctx(make_ctx, **override)
    )


def test_confirm_quote_expired(make_ctx):
    q = founder_quote(expires=NOW - timedelta(seconds=1))
    ctx = _confirm_ctx(make_ctx, quotes={"q_1": q})
    assert "quote_expired" in rules_hit(ConfirmOrder("lead_014", "q_1", "h_1"), ctx)


def test_confirm_investor_needs_eligibility(make_ctx):
    q = QuoteInfo(
        "q_i",
        "pass_investor",
        frozenset({D("549")}),
        business_version=1,
        expires_at=NOW + timedelta(minutes=30),
    )
    ctx = make_ctx(
        lead=lead("lead_024", "investor"),
        quotes={"q_i": q},
        holds={"h_i": HoldInfo("h_i", "q_i", NOW + timedelta(minutes=10))},
        approvals={"q_i": Approval("q_i", "dev_api")},
    )
    a = ConfirmOrder("lead_024", "q_i", "h_i")
    assert "eligibility_missing" in rules_hit(a, ctx)
    ctx.eligibility = {"pass_investor": "requested"}
    assert rules_hit(a, ctx) == set()


def test_matchmaking_only_on_request(make_ctx):
    slots = {"meet_01": SlotInfo("meet_01", 1), "meet_02": SlotInfo("meet_02", 0)}
    ctx = make_ctx(meeting_slots=slots)
    assert "matchmaking_not_requested" in rules_hit(RequestMatchmaking("lead_014", "meet_01"), ctx)
    ctx.facts = {"matchmaking_requested": True}
    assert rules_hit(RequestMatchmaking("lead_014", "meet_01"), ctx) == set()
    assert "slot_full" in rules_hit(RequestMatchmaking("lead_014", "meet_02"), ctx)


@pytest.mark.parametrize(
    "fields,if_match,rule",
    [
        ({"deal_stage": "booked"}, '"1"', "stage_booked_server_only"),
        ({"deal_stage": "contacted"}, '"1"', "stage_backwards"),
        ({"intent_score": 99}, '"1"', "field_not_writable"),
        ({"next_action": "follow up"}, None, "needs_if_match"),
    ],
)
def test_patch_rules(make_ctx, fields, if_match, rule):
    assert rule in rules_hit(PatchLead("lead_014", fields, if_match), make_ctx())


def test_patch_forward_ok(make_ctx):
    ctx = make_ctx(lead=lead(stage="qualified"))
    assert rules_hit(PatchLead("lead_014", {"deal_stage": "proposal_sent"}, '"1"'), ctx) == set()


def test_template_integrity(make_ctx):
    from gc_agent.policy.templates import render

    ok = msg(render("travel_not_included", "tr"), template_id="travel_not_included")
    assert rules_hit(ok, make_ctx()) == set()
    bad = msg("Uçuş dahil!", template_id="travel_not_included")
    assert "template_modified" in rules_hit(bad, make_ctx())
