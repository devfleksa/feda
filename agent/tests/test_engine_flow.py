"""Conversation flows through ``step()``: a fake executor answers commands the way the
sandbox does, and every plan that speaks is acknowledged with MessageSent."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from gc_agent.engine import Catalog, LeadState, Observation, Phase, Tuning, step
from gc_agent.engine.step import (
    ConfirmFailed,
    EligibilityUpdate,
    HoldCreated,
    HoldFailed,
    Inbound,
    MessageSent,
    OptOut,
    OrderConfirmed,
    QuoteCreated,
    Tick,
)
from gc_agent.policy.actions import (
    ConfirmOrder,
    CreateHold,
    CreateQuote,
    RequestEligibility,
)

SEED = json.loads((Path(__file__).parent / "fixtures" / "seed_catalog.json").read_text())
NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
T = Tuning()
PRICES = {"pass_founder": 289, "pass_community": 169, "pass_student": 89, "pass_investor": 549}
DISCOUNT = {"EARLY20": 57.8, "USFOUNDER40": 40}


def catalog() -> Catalog:
    return Catalog.from_api(
        SEED["tickets"], SEED["agenda"], SEED["meeting_slots"], SEED["campaigns"], 1
    )


class FakeSandbox:
    """Answers commands like the sandbox (prices and campaigns from the seed)."""

    def __init__(
        self, us: bool = True, sold_out: set[str] = frozenset(), confirm_error: str | None = None
    ):
        self.us, self.sold_out, self.confirm_error = us, set(sold_out), confirm_error
        self.n = 0
        self.quotes: dict[str, dict] = {}
        self.calls: list = []

    def run(self, cmd):
        self.calls.append(cmd)
        self.n += 1
        if isinstance(cmd, CreateQuote):
            eligible = []
            if cmd.tier_id == "pass_founder":
                eligible = [{"code": "EARLY20", "discount_usd": 57.8}]
                if self.us:
                    eligible.append({"code": "USFOUNDER40", "discount_usd": 40})
            base = PRICES[cmd.tier_id] * cmd.quantity
            disc = DISCOUNT.get(cmd.campaign_code or "", 0)
            q = {
                "quote_id": f"q{self.n}",
                "tier_id": cmd.tier_id,
                "quantity": cmd.quantity,
                "base_price_usd": base,
                "campaign_code": cmd.campaign_code,
                "discount_usd": disc,
                "final_price_usd": round(base - disc, 2),
                "eligible_campaigns": eligible,
                "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                "business_version": 1,
            }
            self.quotes[q["quote_id"]] = q
            return QuoteCreated(quote=q)
        if isinstance(cmd, CreateHold):
            tier = self.quotes[cmd.quote_id]["tier_id"]
            if tier in self.sold_out:
                return HoldFailed(code="TIER_SOLD_OUT")
            return HoldCreated(
                hold={
                    "hold_id": f"h{self.n}",
                    "quote_id": cmd.quote_id,
                    "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
                }
            )
        if isinstance(cmd, ConfirmOrder):
            if self.confirm_error:
                err, self.confirm_error = self.confirm_error, None
                return ConfirmFailed(code=err)
            q = self.quotes[cmd.quote_id]
            state = (
                "pending_approval"
                if q["tier_id"] in ("pass_student", "pass_investor")
                else "confirmed_mock"
            )
            return OrderConfirmed(
                order={
                    "order_id": f"o{self.n}",
                    "quote_id": cmd.quote_id,
                    "tier_id": q["tier_id"],
                    "state": state,
                }
            )
        if isinstance(cmd, RequestEligibility):
            return EligibilityUpdate(tier_id=cmd.tier_id, status="approved")
        raise AssertionError(f"unexpected command {cmd}")


class Driver:
    def __init__(self, lead: dict | None = None, perms: dict | None = None, **sandbox):
        lead = lead or SEED["lead_014"]
        rs = {
            "deal_stage": "contacted",
            "permissions": perms
            or {"voice": True, "whatsapp": True, "email": True, "opted_out_all": False},
        }
        self.state = LeadState.from_crm(lead, rs, T)
        self.cat = catalog()
        self.box = FakeSandbox(**sandbox)
        self.said: list[list[str]] = []  # move kinds of every message we sent
        self.last = None

    def feed(self, sig, channel="whatsapp"):
        """Run one signal plus every command/result it triggers; return the spoken moves."""
        spoken: list = []
        queue = [sig]
        while queue:
            r = step(self.state, queue.pop(0), self.cat, T, NOW)
            self.state, self.last = r.state, r
            for cmd in r.plan.commands:
                queue.append(self.box.run(cmd))
            if r.plan.moves:
                spoken = r.plan.moves
                self.said.append([m.kind for m in r.plan.moves])
                ack = MessageSent(
                    channel=channel, moves=[{"kind": m.kind, "args": m.args} for m in r.plan.moves]
                )
                self.state = step(self.state, ack, self.cat, T, NOW).state
        return spoken

    def says(self, **obs):
        return self.feed(Inbound(channel="whatsapp", obs=Observation(**obs)))

    @property
    def phase(self):
        return self.last.phase


def kinds(moves):
    return [m.kind for m in moves]


def test_elif_happy_path_two_quote_campaign_check():
    d = Driver()
    opener = d.feed(Tick())
    assert kinds(opener) == ["open", "confirm_role"]
    assert opener[0].args["hook"][0]["key"] == "ag_04"  # matchmaking window first for founders

    m = d.says(
        roles=["founder"],
        goals=["raise_funding", "ai_tech"],
        questions=["Is an investor meeting guaranteed?"],
        objections=["investor_match"],
        intent="question",
    )
    assert kinds(m) == ["answer", "handle_objection", "ask"] and m[-1].args["slot"] == "budget"
    assert "application" in m[1].args["matchmaking"]
    assert "guarant" not in json.dumps(m[1].args)  # never hand the composer the word

    m = d.says(budget_usd=300, intent="info")
    # probe quote (no code) → server lists EARLY20 + USFOUNDER40 → re-quote with the bigger saving
    quotes = [c for c in d.box.calls if isinstance(c, CreateQuote)]
    assert [(q.tier_id, q.campaign_code) for q in quotes] == [
        ("pass_founder", None),
        ("pass_founder", "EARLY20"),
    ]
    assert kinds(m) == ["present_offer", "ask_for_yes"]
    assert m[0].args["final_price_usd"] == "231.20" and m[0].args["campaign_code"] == "EARLY20"
    assert d.state.deal_stage == "contacted"  # CRM patch is the orchestrator's; plan carries it
    assert d.phase == Phase.OFFER

    m = d.says(accepts=True, intent="accept")
    assert [type(c).__name__ for c in d.box.calls[-2:]] == ["CreateHold", "ConfirmOrder"]
    assert d.phase == Phase.DONE
    assert kinds(m) == ["confirm_booking", "suggest_matchmaking"]


def test_eu_founder_gets_only_eligible_campaign():
    lead = dict(SEED["lead_014"], location={"country": "DE"})
    d = Driver(lead=lead, us=False)
    d.feed(Tick())
    d.says(roles=["founder"], goals=["learn_playbooks"], budget_usd=400)
    quotes = [c for c in d.box.calls if isinstance(c, CreateQuote)]
    assert [q.campaign_code for q in quotes] == [None, "EARLY20"]


def test_community_needs_one_quote_only():
    d = Driver(lead=dict(SEED["lead_014"], segment="operator"))
    d.feed(Tick())
    m = d.says(roles=["operator"], goals=["ai_tech"])
    quotes = [c for c in d.box.calls if isinstance(c, CreateQuote)]
    assert len(quotes) == 1 and quotes[0].tier_id == "pass_community"
    assert kinds(m) == ["present_offer", "ask_for_yes"] and m[0].args["final_price_usd"] == "169.00"


def test_no_goal_gets_hook_then_offer():
    d = Driver(lead=dict(SEED["lead_014"], segment="operator"))
    d.feed(Tick())
    m = d.says(roles=["operator"], goals_none=True, intent="info")
    # opener already showed the hook, so the ticket is clear and the customer engaged
    assert d.state.convo.hook_delivered
    assert kinds(m) == ["present_offer", "ask_for_yes"]


def test_no_goal_without_prior_hook_gets_hook():
    d = Driver(lead=dict(SEED["lead_014"], segment=None))
    m = d.says(roles=["operator"], goals_none=True, intent="info")  # inbound first, no opener
    assert kinds(m) == ["hook"] and m[0].args["items"]
    # silence after the hook: the follow-up is a concrete offer, still counted as a touch
    assert kinds(d.feed(Tick())) == ["present_offer", "ask_for_yes"]
    assert d.state.convo.touches == 1


def test_budget_drop_after_offer_requotes_lower_tier():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["networking"], budget_usd=300)
    assert d.phase == Phase.OFFER
    m = d.says(budget_usd=170, objections=["price"], intent="objection")
    assert d.state.commerce.offer_quote("pass_community", 1, NOW, 1) is not None
    assert kinds(m) == ["handle_objection", "present_offer", "ask_for_yes"]
    assert m[1].args["tier_id"] == "pass_community"


def test_sold_out_at_hold_offers_alternative():
    d = Driver(sold_out={"pass_founder"})
    d.feed(Tick())
    d.says(roles=["founder"], goals=["networking"], budget_usd=400)
    m = d.says(accepts=True, intent="accept")
    assert "pass_founder" in d.state.commerce.sold_out
    assert kinds(m) == ["present_offer", "ask_for_yes"]
    assert (
        m[0].args["tier_id"] == "pass_community" and "sold_out:pass_founder" in m[0].args["notices"]
    )
    assert d.state.commerce.order is None


def test_confirmation_missing_asks_explicitly_no_order():
    d = Driver(confirm_error="GUEST_CONFIRMATION_MISSING")
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    m = d.says(accepts=True, intent="accept")
    assert d.state.commerce.order is None and d.phase == Phase.CLOSE
    assert kinds(m) == ["ask_for_yes"] and m[0].args.get("explicit")
    d.says(accepts=True, intent="accept")
    assert d.state.commerce.order is not None


def test_explicit_yes_to_the_quote_books_once():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    assert d.state.commerce.presented() is not None and d.state.commerce.order is None
    d.says(intent="question", questions=["Is lunch included?"])  # no yes → no order
    assert d.state.commerce.order is None
    d.says(accepts=True, intent="accept")  # the extractor's yes is enough (no Jev key)
    assert d.state.commerce.order is not None
    assert sum(isinstance(c, ConfirmOrder) for c in d.box.calls) == 1


def test_yes_to_a_different_ticket_does_not_book_the_one_on_the_table():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    q = d.state.commerce.presented()
    d.says(accepts=True, intent="accept", requested_tier="pass_community")
    assert d.state.commerce.order is None or d.state.commerce.order.tier_id != q.tier_id


def test_yes_without_quote_on_table_offers_first():
    d = Driver(lead=dict(SEED["lead_014"], segment="operator"))
    m = d.says(roles=["operator"], accepts=True, intent="accept")
    assert d.state.commerce.order is None
    assert kinds(m)[-2:] == ["present_offer", "ask_for_yes"]


def test_student_eligibility_flow():
    d = Driver(lead=dict(SEED["lead_014"], segment="student"))
    d.feed(Tick())
    m = d.says(roles=["student"], goals=["career"])
    assert kinds(m) == ["ask"] and m[0].args["slot"] == "evidence"
    m = d.says(evidence="university .edu e-mail")
    assert any(
        isinstance(c, RequestEligibility) and c.note == "university .edu e-mail"
        for c in d.box.calls
    )
    assert kinds(m) == ["present_offer", "ask_for_yes"] and m[0].args["pending_approval_order"]
    d.says(accepts=True, intent="accept")
    assert d.state.commerce.order.state == "pending_approval"


def test_opt_out_stops_everything():
    d = Driver()
    d.feed(Tick())
    d.feed(OptOut(scope="all"))
    assert d.feed(Tick()) == [] and d.phase == Phase.STOP
    assert d.says(questions=["hello?"]) == []


def test_decline_goes_lost_and_patches_crm():
    d = Driver()
    d.feed(Tick())
    m = d.says(intent="decline")
    assert d.phase == Phase.LOST and kinds(m) == ["close_politely"]
    assert d.last.plan.crm.get("deal_stage") == "not_interested"


def test_follow_ups_are_capped():
    d = Driver()
    sent = [kinds(d.feed(Tick())) for _ in range(6)]
    assert sent[0] == ["open", "confirm_role"]
    assert sum(1 for s in sent if s) == T.max_touches  # opener + 2 follow-ups, then quiet


def test_stale_quote_is_requoted():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    for q in d.state.commerce.quotes.values():
        q.expires_at = NOW - timedelta(minutes=1)
    before = len(d.box.calls)
    m = d.says(questions=["what does it include?"], intent="question")
    assert len(d.box.calls) > before and kinds(m) == ["answer", "present_offer", "ask_for_yes"]


def test_hold_failure_stale_needs_new_yes():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    acc = d.state.commerce.presented_quote_id
    d.state.commerce.accepted_quote_id = acc  # as if the yes arrived and the hold then failed
    r = step(d.state, HoldFailed(code="QUOTE_STALE"), d.cat, T, NOW)
    assert r.state.commerce.accepted_quote_id is None and acc not in r.state.commerce.quotes
    assert r.phase == Phase.OFFER and [type(c).__name__ for c in r.plan.commands] == ["CreateQuote"]


def test_seed_booked_lead_is_never_pitched():
    """Found on live data: lead_010 / lead_021 are booked in /runs/{id}/state."""
    d = Driver()
    d.state.deal_stage = "booked"
    assert d.feed(Tick()) == [] and d.phase == Phase.DONE
    m = d.says(questions=["What time does it start?"], accepts=True, intent="question")
    assert kinds(m) == ["answer", "service"]
    assert not any(isinstance(c, (CreateQuote, CreateHold, ConfirmOrder)) for c in d.box.calls)


def test_state_roundtrips_json():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    again = LeadState.model_validate_json(d.state.model_dump_json())
    assert again.model_dump(mode="json") == d.state.model_dump(mode="json")
    # the reloaded state decides exactly like the live one
    a = step(d.state, Tick(), d.cat, T, NOW)
    b = step(again, Tick(), d.cat, T, NOW)
    assert a.trace == b.trace and a.plan.crm == b.plan.crm


# ---- regressions from live dev run v0.2 (2026-11-29) ----


def test_vague_other_role_does_not_override_crm_founder():
    d = Driver()  # CRM segment founder
    d.feed(Tick())
    d.says(roles=["other"], asks_price=True, intent="question")
    assert d.state.profile.role_set(T) == ["founder"]
    assert [c.tier_id for c in d.box.calls if isinstance(c, CreateQuote)][-1] == "pass_founder"


def test_price_request_quotes_on_crm_role_instead_of_asking_again():
    d = Driver()
    d.feed(Tick())
    m = d.says(questions=["Net fiyat nedir?"], asks_price=True, intent="question")
    assert kinds(m) == ["answer", "present_offer", "ask_for_yes"]
    assert m[1].args["final_price_usd"] == "231.20"


def test_no_thank_you_ping_pong_after_booking_or_decline():
    d = Driver()
    d.feed(Tick())
    d.says(roles=["founder"], goals=["ai_tech"], budget_usd=400)
    d.says(accepts=True, intent="accept")
    assert d.phase == Phase.DONE
    assert d.says(intent="other") == []  # "Teşekkürler."
    assert kinds(d.says(questions=["Saat kaçta başlıyor?"], intent="question")) == [
        "answer",
        "service",
    ]
    lost = Driver()
    lost.feed(Tick())
    assert kinds(lost.says(intent="decline")) == ["close_politely"]
    assert lost.says(intent="other") == []  # second "thanks": stay quiet


def test_investor_price_question_requests_eligibility_and_answers_with_the_quote():
    # Asked the price: request approval right away (no evidence round-trip) and answer
    # once with the real quote (run v0.3: "pending" and the offer crossed in the chat).
    d = Driver(lead=dict(SEED["lead_014"], segment="investor"))
    d.feed(Tick())
    m = d.says(asks_price=True, questions=["Fiyat nedir?"], intent="question")
    assert kinds(m) == ["answer", "present_offer", "ask_for_yes"]
    assert m[1].args["final_price_usd"] == "549.00"
