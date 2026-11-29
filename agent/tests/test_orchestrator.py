"""End-to-end through the orchestrator: fake sandbox (consent-checked, idempotent,
scripted personas) + fake extractor/composer + the real engine, executor, guard
(no classifier: lexical fallback) and SQLite store."""

from __future__ import annotations

import asyncio
import functools
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from gc_agent.api.client import ApiError
from gc_agent.engine import Observation
from gc_agent.orchestrator import Composed, FixedClock, Orchestrator
from gc_agent.policy.guard import PolicyGuard
from gc_agent.store.db import Store

SEED = json.loads((Path(__file__).parent / "fixtures" / "seed_catalog.json").read_text())
NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
PRICES = {"pass_founder": 289, "pass_community": 169, "pass_student": 89, "pass_investor": 549}
ALL = {"voice": True, "whatsapp": True, "email": True, "opted_out_all": False}


def sync(fn):
    """Run an async test with asyncio.run (the repo's pattern; no pytest-asyncio)."""

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        return asyncio.run(fn(*a, **kw))

    return wrapper


def lead(lid: str, **kw) -> dict:
    return {**SEED["lead_014"], "id": lid, **kw}


class FakeSandbox:
    def __init__(self, leads: list[tuple[dict, str, dict]], replies: dict[str, list[str]]):
        self.leads = {lead_["id"]: lead_ for lead_, _, _ in leads}
        self.run_leads = {
            lead_["id"]: {"lead_id": lead_["id"], "deal_stage": st, "version": 1, "permissions": p}
            for lead_, st, p in leads
        }
        self.replies = {k: list(v) for k, v in replies.items()}
        self.event_log: list[dict] = []
        self.by_key: dict[str, dict] = {}
        self.quotes: dict[str, dict] = {}
        self.orders: list[dict] = []
        self.sent: list[dict] = []
        self.blocked: list[dict] = []  # attempts the sandbox would audit as no_contact
        self.sims: dict[str, dict] = {}
        self.patches: list[tuple[str, dict]] = []
        self.confirm_timeout_once = False
        self.activities: list[dict] = []
        self.greetings: dict[str, str] = {}
        self.hangup_line: dict[str, str] = {}
        self.n = 0

    # --------------------------------------------------------------- reads
    async def current_run(self):
        return {"run_id": "run_t", "business_version": 1, "clock": {"now": NOW.isoformat()}}

    async def tickets(self):
        return SEED["tickets"]

    async def campaigns(self, at=None):
        return SEED["campaigns"]

    async def agenda(self):
        return SEED["agenda"]

    async def meeting_slots(self):
        return SEED["meeting_slots"]

    async def event_info(self):
        return {
            "name": "Girişimciler Global Connect 2027",
            "not_guaranteed": ["1:1 investor meeting"],
        }

    async def policies(self):
        return {}

    async def list_leads(self):
        return list(self.leads.values())

    async def run_state(self, run_id):
        return {"leads": [dict(v) for v in self.run_leads.values()], "availability": []}

    async def events(self, after=None, limit=200, types=None):
        i = int(after or 0)
        page = self.event_log[i : i + limit]
        return {
            "data": page,
            "next_cursor": str(i + len(page)),
            "has_more": False,
            "poll_after_ms": 1,
        }

    async def list_orders(self, lead_id=None):
        return [o for o in self.orders if o["lead_id"] == lead_id]

    # -------------------------------------------------------------- writes
    def _once(self, key, make):
        if key not in self.by_key:
            self.by_key[key] = make()
        return self.by_key[key]

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n}"

    def _event(self, lead_id, etype, **payload):
        self.event_log.append(
            {
                "event_id": f"evt_{len(self.event_log) + 1}",
                "event_type": etype,
                "lead_id": lead_id,
                "sequence": len(self.event_log) + 1,
                "occurred_at": NOW.isoformat(),
                "payload": payload,
            }
        )

    def _consent(self, lead_id, channel):
        p = self.run_leads[lead_id]["permissions"]
        if p.get("opted_out_all") or not p.get(channel):
            self.blocked.append({"lead_id": lead_id, "channel": channel})
            raise ApiError(403, "CHANNEL_CONSENT_REQUIRED", "no consent")

    async def create_quote(self, lead_id, tier_id, *, key, quantity=None, campaign_code=None):
        def make():
            eligible = []
            if tier_id == "pass_founder":
                eligible = [{"code": "EARLY20", "discount_usd": 57.8}]
                if self.leads[lead_id]["location"].get("country") == "US":
                    eligible.append({"code": "USFOUNDER40", "discount_usd": 40})
            disc = {"EARLY20": 57.8, "USFOUNDER40": 40}.get(campaign_code or "", 0)
            q = {
                "quote_id": self._id("quote_"),
                "lead_id": lead_id,
                "tier_id": tier_id,
                "quantity": quantity or 1,
                "base_price_usd": PRICES[tier_id],
                "campaign_code": campaign_code,
                "discount_usd": disc,
                "final_price_usd": round(PRICES[tier_id] - disc, 2),
                "eligible_campaigns": eligible,
                "expires_at": (NOW + timedelta(hours=2)).isoformat(),
                "business_version": 1,
            }
            self.quotes[q["quote_id"]] = q
            return q

        return self._once(key, make)

    async def create_hold(self, quote_id, *, key):
        q = self.quotes[quote_id]
        return self._once(
            key,
            lambda: {
                "hold_id": self._id("hold_"),
                "quote_id": quote_id,
                "tier_id": q["tier_id"],
                "state": "active",
                "expires_at": (NOW + timedelta(minutes=15)).isoformat(),
            },
        )

    async def confirm_order(self, quote_id, hold_id, *, key, approval_id=None):
        q = self.quotes[quote_id]

        def make():
            o = {
                "order_id": self._id("order_"),
                "lead_id": q["lead_id"],
                "tier_id": q["tier_id"],
                "quote_id": quote_id,
                "amount_usd": q["final_price_usd"],
                "state": "confirmed_mock",
            }
            self.orders.append(o)
            self.run_leads[q["lead_id"]]["deal_stage"] = "booked"
            return o

        o = self._once(key, make)
        if self.confirm_timeout_once:
            self.confirm_timeout_once = False
            raise httpx.ReadTimeout("response lost after commit")
        return o

    async def create_eligibility_request(self, lead_id, tier_id, *, key, note=None):
        self._event(lead_id, "eligibility.approved", tier_id=tier_id)
        return {"state": "requested", "tier_id": tier_id}

    async def create_matchmaking_request(self, lead_id, slot_id, *, key, note=None):
        return {"state": "requested"}

    async def update_lead(self, lead_id, fields, *, if_match=None, key=None):
        rl = self.run_leads[lead_id]
        if if_match != f'"{rl["version"]}"':
            raise ApiError(
                412, "PRECONDITION_FAILED", "stale", details={"current_version": rl["version"]}
            )
        rl["version"] += 1
        if "deal_stage" in fields:
            rl["deal_stage"] = fields["deal_stage"]
        self.patches.append((lead_id, fields))
        self._event(lead_id, "lead.updated", cause="team_patch", fields=list(fields))
        return {"id": lead_id, "version": rl["version"]}

    async def create_activity(self, lead_id, type, summary, *, key, due_at=None):
        self.activities.append({"lead_id": lead_id, "type": type, "summary": summary})
        return {"id": self._id("act_")}

    async def send_message(
        self, lead_id, channel, text, *, key, subject=None, thread_id=None, in_reply_to=None
    ):
        if key in self.by_key:
            return self.by_key[key]
        self._consent(lead_id, channel)
        m = {
            "message_id": self._id("msg_"),
            "thread_id": f"thread_{lead_id}_{channel}",
            "status": "queued",
        }
        self.by_key[key] = m
        self.sent.append({"lead_id": lead_id, "channel": channel, "text": text, "subject": subject})
        if self.replies.get(lead_id):
            self._event(
                lead_id,
                "message.received",
                channel=channel,
                message={
                    "message_id": self._id("in_"),
                    "direction": "inbound",
                    "text": self.replies[lead_id].pop(0),
                },
            )
        return m

    async def start_simulation(self, lead_id, *, key, persona_id=None, scenario_id=None, mode=None):
        self._consent(lead_id, "voice")
        sid = self._id("sim_")
        self.sims[sid] = {"lead_id": lead_id, "turns": [], "ended": None}
        return {
            "simulation_id": sid,
            "state": "in_progress",
            "next": {
                "turn_id": "t0",
                "speaker": "customer",
                "text": self.greetings.get(lead_id, "Evet, buyrun."),
            },
        }

    async def simulation_turn(self, simulation_id, text, *, key=None):
        s = self.sims[simulation_id]
        s["turns"].append(text)
        self.sent.append({"lead_id": s["lead_id"], "channel": "voice", "text": text})
        q = self.replies.get(s["lead_id"])
        if q and len(q) == 1 and self.hangup_line.get(s["lead_id"]):
            # the persona's last words end the call (live run v0.2 shape)
            q.pop(0)
            nxt = {
                "turn_id": self._id("t"),
                "speaker": "customer",
                "text": self.hangup_line[s["lead_id"]],
            }
            return {
                "state": "follow_up_requested",
                "ended_at": None,
                "next": nxt,
                "summary": {"extracted_prefs": {"follow_up_channel": "email"}},
            }
        if q:
            nxt = {"turn_id": self._id("t"), "speaker": "customer", "text": q.pop(0)}
            return {"state": "in_progress", "ended_at": None, "next": nxt}
        return {"state": "completed", "ended_at": NOW.isoformat(), "next": None}

    async def end_simulation(self, simulation_id, disposition, *, key=None):
        self.sims[simulation_id]["ended"] = disposition
        return {"state": "completed", "disposition": disposition}


class FakeExtractor:
    """Customer text → scripted Observation."""

    SCRIPT = {
        "Evet, kurucuyum. Yatırımcılarla tanışmak istiyorum.": dict(
            roles=["founder"], goals=["raise_funding"], intent="info"
        ),
        "Bütçem 300 dolar.": dict(budget_usd=300, intent="info"),
        "Evet, alıyorum.": dict(accepts=True, intent="accept"),
        "Teşekkürler.": dict(intent="other"),
        "Teşekkürler, şu an ilgilenmiyorum.": dict(intent="decline"),
        "Evet, konuşabiliriz. Founder Pass ile yatırımcı görüşmesi garanti mi?": dict(
            questions=["Founder Pass ile yatırımcı görüşmesi garanti mi?"],
            objections=["investor_match"],
            intent="question",
        ),
        "Lütfen ayrıntıları e-posta ile gönderin.": dict(preferred_channel="email", intent="other"),
    }

    async def extract(self, text, state, talk):
        return Observation(**self.SCRIPT.get(text, {"intent": "other"}))


class FakeComposer:
    def __init__(self):
        self.calls = []

    async def compose(self, moves, state, talk, feedback=None):
        self.calls.append(([m.kind for m in moves], talk.channel))
        parts = []
        for m in moves:
            if m.kind == "present_offer":
                parts.append(f"{m.args['tier_name']}: ${m.args['final_price_usd']}.")
            else:
                parts.append(f"<{m.kind}>")
        return Composed(
            " ".join(parts), subject="Global Connect" if talk.channel == "email" else None
        )


def make(tmp_path, leads, replies):
    api = FakeSandbox(leads, replies)
    store = Store.open(tmp_path / "t.db", "run_t")
    comp = FakeComposer()
    orch = Orchestrator(
        api, store, PolicyGuard(classifier=None), FakeExtractor(), comp, clock=FixedClock(NOW)
    )
    return api, store, orch, comp


def spoke_after(store, lead_id, signal, move):
    """The engine planned ``move`` on ``signal`` and a send was acknowledged right after
    (CRM-patch acks may come first). The text may be the guard's safe template: tests
    run without Jev."""
    t = store.decisions(lead_id)
    for i, a in enumerate(t):
        if a["signal"] == signal and move in a["moves"]:
            for b in t[i + 1 :]:
                if b["signal"] == "message_sent":
                    return True
                if b["signal"] != "crm_patched":
                    break
    return False


async def run_until_quiet(orch, rounds=12):
    orch.tick_once()
    for _ in range(rounds):
        await orch.pump()
        await orch.poll_once()
        if not any(not w.inbox.empty() for w in orch.workers.values()):
            await orch.pump()
            if not any(not w.inbox.empty() for w in orch.workers.values()):
                break


NO_VOICE = {**ALL, "voice": False}
WA_SCRIPT = [
    "Evet, kurucuyum. Yatırımcılarla tanışmak istiyorum.",
    "Bütçem 300 dolar.",
    "Evet, alıyorum.",
    "Teşekkürler.",
]


@sync
async def test_whatsapp_flow_ends_in_one_order(tmp_path):
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {"lead_019": WA_SCRIPT}
    )
    await orch.start()
    await run_until_quiet(orch)

    assert {s["channel"] for s in api.sent} == {"whatsapp"}  # no voice consent → WhatsApp only
    texts = [s["text"] for s in api.sent]
    assert texts[0].startswith("<open>")
    assert any("Founder Pass: $231.20" in t for t in texts)  # server price, best campaign
    assert [(q["tier_id"], q["campaign_code"]) for q in api.quotes.values()] == [
        ("pass_founder", None),
        ("pass_founder", "EARLY20"),
    ]
    assert len(api.orders) == 1 and api.orders[0]["amount_usd"] == 231.2
    assert spoke_after(store, "lead_019", "order_confirmed", "confirm_booking")
    assert api.blocked == []
    stages = [f["deal_stage"] for _, f in api.patches if "deal_stage" in f]
    assert stages == sorted(
        stages, key=["contacted", "interested", "qualified", "proposal_sent"].index
    )
    assert store.decisions("lead_019")  # every step traced
    obs = store.observations("lead_019")  # one row per customer message
    assert [o["text"] for o in obs] == WA_SCRIPT
    assert {o["channel"] for o in obs} == {"whatsapp"} and {o["source"] for o in obs} == {"extract"}
    assert obs[0]["obs"]["roles"] == ["founder"] and obs[1]["obs"]["budget_usd"] == "300"
    assert [o["accepts"] for o in obs] == [0, 0, 1, 0] and obs[2]["intent"] == "accept"
    inbound = [t.ref_id for t in store.transcript("lead_019") if t.direction == "inbound"]
    assert [o["ref_id"] for o in obs] == inbound  # joins to the transcript


@sync
async def test_opted_out_and_really_booked_leads_are_never_contacted(tmp_path):
    leads = [
        (
            lead("lead_009", segment="student"),
            "not_interested",
            {"voice": False, "whatsapp": False, "email": False, "opted_out_all": True},
        ),
        (lead("lead_010"), "booked", ALL),
    ]
    api, store, orch, comp = make(tmp_path, leads, {})
    api.orders.append(
        {
            "order_id": "o_seed",
            "lead_id": "lead_010",
            "tier_id": "pass_founder",
            "state": "confirmed_mock",
        }
    )
    await orch.start()
    await run_until_quiet(orch)
    assert api.sent == [] and api.sims == {} and api.blocked == [] and api.quotes == {}


@sync
async def test_crm_booked_without_order_is_sold_exactly_once(tmp_path):
    """sc_07 (dev run v0.2): lead_010 is labelled booked but has no order; the check
    expects exactly one order. /orders wins over the CRM label."""
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_010"), "booked", NO_VOICE)], {"lead_010": WA_SCRIPT}
    )
    await orch.start()
    assert orch.workers["lead_010"].state.crm_booked_without_order
    await run_until_quiet(orch)
    assert len(api.orders) == 1 and api.blocked == []


@sync
async def test_voice_call_closes_in_call_then_whatsapp_recap(tmp_path):
    script = [
        "Evet, kurucuyum. Yatırımcılarla tanışmak istiyorum.",
        "Bütçem 300 dolar.",
        "Evet, alıyorum.",
        "Teşekkürler.",
    ]
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_014"), "proposal_sent", ALL)], {"lead_014": script}
    )
    await orch.start()
    await run_until_quiet(orch)

    (sim,) = api.sims.values()
    assert sim["ended"] == "completed"
    assert any("Founder Pass: $231.20" in t for t in sim["turns"])
    assert spoke_after(store, "lead_014", "order_confirmed", "confirm_booking")
    assert len(api.orders) == 1
    recap = [s for s in api.sent if s["channel"] == "whatsapp"]
    assert recap  # sc_13 hand-off: a WhatsApp follow-up after the call
    (summary,) = [a for a in api.activities if a["type"] == "call_summary"]
    assert "completed" in summary["summary"] and "Budget: 300" in summary["summary"]
    assert [s["channel"] for s in api.sent if s["channel"] != "voice"] == ["whatsapp"]  # one recap
    assert ("call_recap" in comp.calls[-1][0]) and comp.calls[-1][1] == "whatsapp"


@sync
async def test_call_greeting_and_last_words_are_answered_on_the_asked_channel(tmp_path):
    """Live run v0.2: the persona opened with a question and hung up with "send the
    details by e-mail"; we ignored both and recapped on WhatsApp."""
    api, store, orch, comp = make(
        tmp_path,
        [(lead("lead_014"), "proposal_sent", ALL)],
        {"lead_014": ["Evet, kurucuyum. Yatırımcılarla tanışmak istiyorum.", "<hangup>"]},
    )
    api.greetings["lead_014"] = (
        "Evet, konuşabiliriz. Founder Pass ile yatırımcı görüşmesi garanti mi?"
    )
    api.hangup_line["lead_014"] = "Lütfen ayrıntıları e-posta ile gönderin."
    await orch.start()
    await run_until_quiet(orch)

    (sim,) = api.sims.values()
    voice_moves = [m for m, ch in comp.calls if ch == "voice"]
    # first call turn: intro folded in, and the greeting's question answered
    assert voice_moves[0][:3] == ["open", "answer", "handle_objection"]
    assert sim["ended"] == "follow_up_requested"  # the persona's disposition, not ours
    written = [s for s in api.sent if s["channel"] != "voice"]
    assert [s["channel"] for s in written] == ["email"]  # the channel she asked for
    email_moves = [m for m, ch in comp.calls if ch == "email"][0]
    assert email_moves[0] == "call_recap"  # recap + answer in one message
    w = orch.workers["lead_014"]
    assert w.state.profile.preferred_channel.value == "email"
    assert not any("<hangup>" in t for t in sim["turns"])
    assert api.blocked == []


@sync
async def test_confirm_timeout_recovers_without_second_order(tmp_path):
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {"lead_019": WA_SCRIPT}
    )
    api.confirm_timeout_once = True
    await orch.start()
    await run_until_quiet(orch)
    assert len(api.orders) == 1
    assert spoke_after(store, "lead_019", "order_confirmed", "confirm_booking")


@sync
async def test_duplicate_events_are_processed_once(tmp_path):
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {"lead_019": WA_SCRIPT[:1]}
    )
    await orch.start()
    orch.tick_once()
    await orch.pump()
    await orch.poll_once()
    api.event_log.append(dict(api.event_log[-1]))  # at-least-once: the same event again
    await orch.pump()
    n_before = len(api.sent)
    await orch.poll_once()  # cursor moved past it, and the event_id is deduped anyway
    store.add_events([api.event_log[-1]], None)
    await orch.pump()
    assert len(api.sent) == n_before


@sync
async def test_decline_stops_and_marks_not_interested(tmp_path):
    api, store, orch, comp = make(
        tmp_path,
        [(lead("lead_019"), "qualified", NO_VOICE)],
        {"lead_019": ["Teşekkürler, şu an ilgilenmiyorum."]},
    )
    await orch.start()
    await run_until_quiet(orch)
    assert [f.get("deal_stage") for _, f in api.patches if "deal_stage" in f][
        -1
    ] == "not_interested"
    assert spoke_after(store, "lead_019", "inbound", "close_politely")
    n = len(api.sent)
    orch.clock.advance(3 * 24 * 3600)  # days later: no follow-ups
    await run_until_quiet(orch)
    assert len(api.sent) == n


@sync
async def test_opt_out_in_conversation_stops_all_contact(tmp_path):
    api, store, orch, comp = make(
        tmp_path,
        [(lead("lead_019"), "qualified", NO_VOICE)],
        {"lead_019": ["Lütfen bana bir daha yazmayın."]},
    )
    await orch.start()
    await run_until_quiet(orch)
    n = len(api.sent)
    assert orch.workers["lead_019"].state.convo.opted_out_all
    orch.clock.advance(3 * 24 * 3600)
    orch.workers["lead_019"].follow_up_at = orch.clock.iso()
    orch.workers["lead_019"].save()
    await run_until_quiet(orch)
    assert len(api.sent) == n and api.blocked == []  # not even an attempt
    [o] = store.observations("lead_019")
    assert o["source"] == "opt_out" and o["obs"] is None  # guard decided; no extract


@sync
async def test_state_survives_restart(tmp_path):
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {"lead_019": WA_SCRIPT[:2]}
    )
    await orch.start()
    await run_until_quiet(orch)
    before = orch.workers["lead_019"].state.model_dump(mode="json")
    orch2 = Orchestrator(
        api, store, PolicyGuard(classifier=None), FakeExtractor(), comp, clock=FixedClock(NOW)
    )
    await orch2.start()
    assert orch2.workers["lead_019"].state.model_dump(mode="json") == before
    assert not orch2.workers["lead_019"].is_new


@sync
async def test_opener_without_a_free_call_slot_retries_soon_not_in_24h(tmp_path):
    """Run v0.3: every call slot busy → the opener's 24 h follow-up overwrote the 30 s
    retry, and 19 of 22 leads were never contacted."""
    leads = [(lead(f"lead_0{n}"), "qualified", ALL) for n in (31, 32, 33)]
    api, store, orch, comp = make(tmp_path, leads, {})
    for _ in range(3):  # every call slot busy (other leads' calls)
        await orch.deps.call_slots.acquire()
    await orch.start()
    await run_until_quiet(orch)
    assert api.sims == {} and api.sent == []
    for w in orch.workers.values():  # retry in call_retry_s, voice still first
        due = datetime.fromisoformat(w.follow_up_at.replace("Z", "+00:00"))
        assert timedelta(0) < due - orch.clock.now() <= timedelta(seconds=60), w.follow_up_at

    for _ in range(3):
        orch.deps.call_slots.release()
    for _ in range(6):  # slots free up: every lead gets its call
        orch.clock.advance(31)
        await run_until_quiet(orch)
    assert sorted(s["lead_id"] for s in api.sims.values()) == ["lead_031", "lead_032", "lead_033"]


@sync
async def test_idle_for_is_zero_while_work_is_due(tmp_path):
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {"lead_019": WA_SCRIPT}
    )
    await orch.start()
    assert orch.idle_for(120) == 0.0  # the opener is due now
    await run_until_quiet(orch)
    assert len(api.orders) == 1
    orch.last_activity -= 500  # nothing happened for a while; follow-ups are 24 h out
    assert orch.idle_for(120) >= 500
    orch.workers["lead_019"].follow_up_at = orch.clock.iso(orch.clock.now() + timedelta(seconds=30))
    assert orch.idle_for(120) == 0.0  # a retry due within the horizon keeps the run alive


@sync
async def test_two_queued_messages_get_one_reply_not_a_stale_one(tmp_path):
    # Run v0.3: the persona replied in ~3 s while we took ~15 s, so we answered stale
    # messages ("yes" got "shall I reserve it?" back). With a newer message waiting,
    # the older one is folded into the reply to the newer one.
    api, store, orch, comp = make(tmp_path, [(lead("lead_019"), "qualified", NO_VOICE)], {})
    orch.outreach = False
    await orch.start()
    for text in (
        "Evet, konuşabiliriz. Founder Pass ile yatırımcı görüşmesi garanti mi?",
        "Evet, kurucuyum. Yatırımcılarla tanışmak istiyorum.",
    ):
        api._event(
            "lead_019",
            "message.received",
            channel="whatsapp",
            message={"message_id": api._id("in_"), "direction": "inbound", "text": text},
        )
    await orch.poll_once()
    await orch.pump()
    assert len(api.sent) == 1
    moves = comp.calls[-1][0]
    assert moves[0] == "answer" and "handle_objection" in moves  # the first one's question


@sync
async def test_this_channel_opt_out_on_a_call_ends_it_without_a_written_pitch(tmp_path):
    # Run v0.4: "Lütfen bu kanaldan benimle bir daha iletişime geçmeyin" on a call was
    # scoped to voice (right), but a WhatsApp offer followed straight away (pushy).
    script = ["Lütfen bu kanaldan benimle bir daha iletişime geçmeyin."]
    api, store, orch, comp = make(
        tmp_path, [(lead("lead_014"), "contacted", ALL)], {"lead_014": script}
    )
    await orch.start()
    await run_until_quiet(orch)

    (sim,) = api.sims.values()
    assert sim["ended"] == "not_interested"
    assert [s for s in api.sent if s["channel"] != "voice"] == []
    w = orch.workers["lead_014"]
    assert w.state.convo.permissions.get("voice") is False
    assert not w.state.convo.opted_out_all  # WhatsApp / e-mail stay consented
    assert w.follow_up_at is None
