"""One lead's serial worker. Every event, tick and API result for this lead goes
through here in order, so a lead never runs two actions at once.

    event/tick ─▶ signal ─▶ engine.step ─▶ commands ─▶ executor ─▶ result signal ─┐
                                  ▲            moves ─▶ compose ─▶ guard ─▶ send   │
                                  └────────────────────────────────────────────────┘

A voice call is just a channel whose "send" returns the customer's next turn: the
worker keeps converse()-ing until the call should end, then recaps on WhatsApp."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

from gc_agent.engine import LeadState, Move, Phase, StepResult, Tuning, step
from gc_agent.engine.step import EligibilityUpdate, Inbound, MessageSent, OptOut, Tick
from gc_agent.orchestrator.clock import RunClock
from gc_agent.orchestrator.context import CHANNELS, guard_context, talk_language
from gc_agent.orchestrator.executor import Executor
from gc_agent.orchestrator.knowledge import Knowledge
from gc_agent.orchestrator.ports import Composed, Composer, Extractor, TalkContext
from gc_agent.policy.actions import (
    EndCall,
    LogActivity,
    PatchLead,
    RequestMatchmaking,
    SendMessage,
    StartCall,
    VoiceTurn,
)
from gc_agent.policy.context import VoiceSession
from gc_agent.policy.guard import PolicyGuard
from gc_agent.policy.templates import render
from gc_agent.store.db import Turn

log = logging.getLogger(__name__)
STAGES = ["new", "contacted", "interested", "qualified", "proposal_sent", "booked"]
VOICE_PHASES = {Phase.ENGAGE, Phase.DISCOVER, Phase.OFFER, Phase.CLOSE}
DISPOSITION = {
    Phase.DONE: "completed",
    Phase.LOST: "not_interested",
    Phase.STOP: "not_interested",
}
DEFAULT_SUBJECT = "Girişimciler Global Connect 2027"
LIVE_STATES = {"in_progress", "active", None}
DISPOSITIONS = {"follow_up_requested", "completed", "not_interested", "callback_requested"}


@dataclass
class Deps:
    api: Any
    store: Any
    guard: PolicyGuard
    executor: Executor
    knowledge: Knowledge
    clock: RunClock
    extractor: Extractor
    composer: Composer
    tuning: Tuning
    call_slots: asyncio.Semaphore
    llm_slots: asyncio.Semaphore
    voice_max_turns: int = 36  # sandbox cap 40; keep room for a goodbye
    voice_max_s: float = 8.5 * 60  # sandbox cap 10 min
    call_retry_s: int = 30  # no free call slot: try the opener again later
    # Dev testing only (--scenario-personas): lead → open scenario whose persona the
    # sandbox should play on our call. The default dev persona is random per run.
    scenario_personas: dict[str, str] | None = None


class LeadWorker:
    def __init__(self, lead_id: str, d: Deps) -> None:
        self.lead_id, self.d = lead_id, d
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.tick_queued = False
        mem = d.store.get_lead_memory(lead_id)
        f = mem.facts or {}
        self.is_new = "engine" not in f
        if self.is_new:
            k = d.knowledge
            lead = k.leads.get(lead_id, {"id": lead_id})
            self.state = LeadState.from_crm(lead, k.run_leads.get(lead_id), d.tuning)
        else:
            self.state = LeadState.model_validate(f["engine"])
        self.calls_made = int(f.get("calls_made", 0))
        self.email_thread: dict = dict(f.get("email_thread") or {})
        self.crm_sent: dict = dict(f.get("crm_sent") or {})
        self.follow_up_at: str | None = mem.next_action_at
        self.voice: VoiceSession | None = None
        self.last: StepResult | None = None
        self._voice_next: tuple[str, str | None] | None = None  # customer line to answer
        self._call_over = False  # the customer has finished talking on this call
        self._server_ended = False  # the sandbox already closed the session
        self._server_disposition: str | None = None
        self._intro: dict | None = None  # opener args folded into our first call turn
        self._post_call: dict | None = None  # recap folded into the first written reply
        self.server_pref_channel: str | None = f.get("server_pref_channel")
        self._last_said: list[str] = []
        self._retry_at: str | None = None  # the opener waits for a free call slot
        self._quiet_after_call = False  # voice opt-out: no written follow-up after the call

    # ----------------------------------------------------------------- entry

    async def handle(self, kind: str, payload: Any = None) -> None:
        await self._sync_run_state()
        if kind == "event":
            await self.on_event(payload)
        elif kind == "tick":
            self.follow_up_at = None
            await self.process(Tick())
        elif kind == "signal":
            await self.process(payload)
        await self._drain_call()
        self.save()

    def save(self) -> None:
        c = self.state.commerce
        self.d.store.update_lead_memory(
            self.lead_id,
            facts={
                "engine": self.state.model_dump(mode="json"),
                "calls_made": self.calls_made,
                "email_thread": self.email_thread,
                "crm_sent": self.crm_sent,
                "server_pref_channel": self.server_pref_channel,
            },
            quote_id=c.presented_quote_id,
            hold_id=c.hold.hold_id if c.hold else None,
            order_id=c.order.order_id if c.order else None,
            next_action_at=self.follow_up_at,
        )

    # ---------------------------------------------------------------- events

    async def on_event(self, e: dict) -> None:
        t = e.get("event_type") or e.get("type")
        p = e.get("payload") or {}
        if t == "message.received":
            await self.on_message(e, p)
        elif t in ("eligibility.approved", "eligibility.rejected"):
            tier = p.get("tier_id") or (p.get("request") or {}).get("tier_id")
            if tier is None:  # fall back to the tier we asked for
                asked = [x for x, s in self.state.commerce.eligibility.items() if s == "requested"]
                tier = asked[0] if asked else None
            if tier:
                status = "approved" if t.endswith("approved") else "rejected"
                await self.process(EligibilityUpdate(tier_id=tier, status=status))
        elif t == "lead.updated":
            if p.get("cause") == "team_patch":
                return  # our own PATCH coming back
            await self.d.knowledge.refresh_run_state(self.d.api, self.d.clock, max_age_s=0)
            await self._sync_run_state()
        # simulation.*, message.queued/delivered, quote/hold/order echoes: we already
        # know them from our own API responses.

    async def on_message(self, e: dict, p: dict) -> None:
        msg = e.get("message") or p.get("message") or p
        if (msg.get("direction") or "inbound") != "inbound":
            return
        text = (msg.get("text") or "").strip()
        if not text:
            return
        channel = e.get("channel") or p.get("channel") or msg.get("channel") or "whatsapp"
        ref = msg.get("message_id") or e.get("event_id")
        thread = e.get("thread_id") or p.get("thread_id") or msg.get("thread_id")
        if channel == "email":
            self.email_thread = {
                "thread_id": thread,
                "in_reply_to": msg.get("message_id"),
                "subject": msg.get("subject") or self.email_thread.get("subject"),
            }
        self._turn(channel, "inbound", text, ref, thread)
        await self.on_customer_text(text, channel, ref)

    async def on_customer_text(self, text: str, channel: str, ref: str | None) -> None:
        d = self.d
        ctx = guard_context(self.state, d.knowledge, d.clock.now(), voice=self.voice)
        sig = await d.guard.read_inbound(text, ctx, channel=channel)
        d.store.log_guard(sig.as_log(), text)
        if sig.opt_out:
            d.store.log_observation(self.lead_id, channel, text, None, ref_id=ref, source="opt_out")
            for scope in sorted(sig.opt_out_scope):
                await self.process(OptOut(scope=scope))
            if self.voice and ("all" in sig.opt_out_scope or "voice" in sig.opt_out_scope):
                # "Don't contact me on this channel": hang up, and no recap or offer on
                # another channel straight after (run v0.4 pitched on WhatsApp right
                # away). The other channels stay consented: if they write, we answer.
                self._quiet_after_call = True
                await self._end_call("not_interested")
            return
        talk = self.talk(channel)
        async with d.llm_slots:
            obs = await d.extractor.extract(text, self.state, talk)
        d.store.log_observation(
            self.lead_id,
            channel,
            text,
            obs.model_dump(mode="json"),
            ref_id=ref,
            source="extract_failed" if obs.is_degraded else "extract",
            prompt_version=getattr(d.extractor, "prompt_version", None),
        )
        await self.process(Inbound(channel=channel, obs=obs, ref=ref))

    # ------------------------------------------------------------- the loop

    async def process(self, signal: Any) -> None:
        d = self.d
        queue = [signal]
        while queue:
            sig = queue.pop(0)
            r = step(self.state, sig, d.knowledge.catalog, d.tuning, d.clock.now())
            self.state, self.last = r.state, r
            d.store.log_decision(self.lead_id, r.trace)
            for cmd in r.plan.commands:
                res = await self.command(cmd)
                if res is not None:
                    queue.append(res)
            if r.plan.crm and sig.kind != "crm_patched":
                res = await self.patch_crm(r.plan.crm)
                if res is not None:
                    queue.append(res)
            if r.plan.moves:
                sent = await self.speak(r.plan.moves, r)
                if sent is not None:
                    queue.append(sent)
            self._schedule(r)

    async def command(self, cmd: Any) -> Any:
        ex = self.d.executor
        extra = {"matchmaking_requested": True} if isinstance(cmd, RequestMatchmaking) else None
        v = await ex.check(cmd, self.state, extra_facts=extra)
        if not v.allowed:
            return None
        sig, _ = await ex.execute(cmd, self.state)
        return sig

    async def patch_crm(self, fields: dict) -> Any:
        d, lid = self.d, self.lead_id
        fields = {k: v for k, v in fields.items() if self.crm_sent.get(k) != v}
        if not fields:
            return None
        for attempt in range(2):
            version = d.knowledge.version(lid)
            a = PatchLead(lid, fields, if_match=f'"{version}"' if version is not None else None)
            v = await d.executor.check(a, self.state)
            if not v.allowed:
                self.crm_sent.update(fields)  # do not retry a rule-blocked patch every step
                return None
            sig, data = await d.executor.execute(a, self.state, n=attempt)
            if sig is not None:
                self.crm_sent.update(fields)
                if isinstance(data, dict) and data.get("version") is not None:
                    d.knowledge.run_leads.setdefault(lid, {})["version"] = data["version"]
                return sig
            await d.knowledge.refresh_run_state(d.api, d.clock, max_age_s=0)  # 412: new version
        return None

    # ---------------------------------------------------------------- speak

    def allowed_channels(self) -> list[str]:
        cv = self.state.convo
        if cv.opted_out_all:
            return []
        perms = self.d.knowledge.permissions(self.lead_id) or cv.permissions
        if perms.get("opted_out_all"):
            return []
        return [ch for ch in CHANNELS if perms.get(ch) and cv.permissions.get(ch) is not False]

    def pick_channel(self, r: StepResult) -> str | None:
        ok = self.allowed_channels()
        if self.voice and self.voice.active:
            return "voice"
        messaging = [ch for ch in ("whatsapp", "email") if ch in ok]
        pref = self.preferred_channel()
        if pref in messaging:  # they asked for it ("e-posta ile gönderin")
            messaging = [pref] + [c for c in messaging if c != pref]
        if self.state.convo.pending is not None:
            ch = self.state.convo.last_channel
            if ch in messaging:  # they wrote on WhatsApp / e-mail: answer there
                return ch
            return messaging[0] if messaging else None  # said on a call: preferred channel
        if "voice" in ok and self.calls_made == 0 and r.phase in VOICE_PHASES:
            return "voice"
        return messaging[0] if messaging else None

    def preferred_channel(self) -> str | None:
        """Customer's own words first, then the sandbox call summary's follow_up_channel."""
        f = self.state.profile.preferred_channel
        return f.value if f else self.server_pref_channel

    def newer_inbound_waiting(self) -> bool:
        """A newer customer message is already queued for this lead. Answering the
        current one now would reply to a stale message (run v0.3: the persona answers
        in ~3 s, we take ~15 s, so a "yes" got "shall I reserve it?" back). The engine
        keeps the unanswered observation and merges it into the next one."""
        for kind, payload in list(getattr(self.inbox, "_queue", ())):
            if kind != "event" or not isinstance(payload, dict):
                continue
            t = payload.get("event_type") or payload.get("type")
            if t != "message.received":
                continue
            p = payload.get("payload") or {}
            msg = payload.get("message") or p.get("message") or p
            if (msg.get("direction") or "inbound") == "inbound":
                return True
        return False

    async def speak(self, moves: list[Move], r: StepResult) -> MessageSent | None:
        d = self.d
        channel = self.pick_channel(r)
        if channel is None:
            log.info("%s: no consented channel for %s", self.lead_id, [m.kind for m in moves])
            return None
        if channel != "voice" and self.newer_inbound_waiting():
            log.info("%s: newer message queued; answering that one instead", self.lead_id)
            return None
        if channel == "voice" and not (self.voice and self.voice.active):
            started = await self.start_call()
            if started is None:  # no free call slot: try again shortly, keep voice first
                # _schedule() runs after this in the same step; the plan's 24 h follow-up
                # must not overwrite the retry (run v0.3: 19 leads never got an opener).
                self._retry_at = d.clock.iso(d.clock.now() + timedelta(seconds=d.call_retry_s))
                return None
            if started:
                # The customer speaks first ("Evet, buyrun. … garanti mi?"): answer that
                # turn with the opener folded in, instead of talking over it (run v0.2).
                opener = next((m for m in moves if m.kind == "open"), None)
                self._intro = dict(opener.args) if opener else {}
                return None
            if not started:
                channel = next(
                    (c for c in ("whatsapp", "email") if c in self.allowed_channels()), None
                )
                if channel is None:
                    return None
        cv = self.state.convo
        purpose = (
            "reply" if cv.pending is not None else ("service" if r.phase == Phase.DONE else "sales")
        )
        sent = await self._say(moves, channel, purpose)
        return sent

    async def _say(self, moves: list[Move], channel: str, purpose: str) -> MessageSent | None:
        d = self.d
        if channel == "voice" and self._intro is not None:
            moves = [Move("open", self._intro)] + [m for m in moves if m.kind != "open"]
            self._intro = None
        elif channel != "voice" and self._post_call is not None:
            moves = [Move("call_recap", self._post_call)] + moves
            self._post_call = None
        recap = any(m.kind == "call_recap" for m in moves)
        talk = self.talk(channel, recap=recap)
        feedback, action, v = None, None, None
        for _ in range(3):
            async with d.llm_slots:
                composed = await d.composer.compose(moves, self.state, talk, feedback)
            if channel != "voice" and purpose == "reply" and self.newer_inbound_waiting():
                if recap:  # keep the recap for the reply to the newer message
                    self._post_call = next(m.args for m in moves if m.kind == "call_recap")
                log.info("%s: newer message arrived while composing; dropping draft", self.lead_id)
                return None
            tid = None
            if not composed.text.strip():  # LLM down: a safe template beats silence
                tid = "voice_wrap_up" if channel == "voice" else "generic_followup"
                composed = Composed(render(tid, talk.language), composed.subject)
            action = self._action(channel, composed, purpose, moves)
            if tid:
                action = replace(action, template_id=tid)
            v = await d.executor.check(action, self.state, voice=self.voice, recent=talk.recent)
            if v.allowed or v.decision == "deny":
                break
            feedback = v.feedback()
        if not v.allowed:
            if v.decision == "rewrite" and v.fallback:
                tid, text = v.fallback
                action = replace(action, text=text, template_id=tid)
                v = await d.executor.check(action, self.state, voice=self.voice, recent=talk.recent)
            if not v.allowed:
                return None
        sent_at = d.clock.iso()  # before the call: a voice turn returns the next reply
        _, data = await d.executor.execute(action, self.state)
        if data is None:
            return None
        thread = (data or {}).get("thread_id") if isinstance(data, dict) else None
        ref = (data or {}).get("message_id") or (data or {}).get("turn_id")
        self._turn(channel, "outbound", action.text, ref, thread, at=sent_at)
        if channel == "email" and thread:
            self.email_thread.setdefault("thread_id", thread)
        self._last_said = [m.kind for m in moves]
        if channel == "voice":
            self._read_turn_response(data)
        return MessageSent(channel=channel, moves=[{"kind": m.kind, "args": m.args} for m in moves])

    def _action(self, channel: str, c: Composed, purpose: str, moves: list[Move]) -> Any:
        lid = self.lead_id
        if channel == "voice":
            closing = any(m.kind in ("close_politely", "close_call") for m in moves)
            return VoiceTurn(lid, self.voice.simulation_id, c.text, closing=closing)
        if channel == "email":
            et = self.email_thread
            subject = c.subject or (
                f"Re: {et['subject']}" if et.get("subject") else DEFAULT_SUBJECT
            )
            return SendMessage(
                lid,
                "email",
                c.text,
                purpose,
                subject=subject[:200],
                thread_id=et.get("thread_id"),
                in_reply_to=et.get("in_reply_to"),
            )
        return SendMessage(lid, "whatsapp", c.text, purpose)

    # ---------------------------------------------------------------- voice

    async def start_call(self) -> bool | None:
        """True = call started; False = cannot call (guard/API); None = no free slot."""
        d = self.d
        if d.call_slots.locked():
            return None
        await d.call_slots.acquire()
        a = StartCall(
            self.lead_id, "sales", scenario_id=(d.scenario_personas or {}).get(self.lead_id)
        )
        v = await d.executor.check(a, self.state)
        data = None
        if v.allowed:
            _, data = await d.executor.execute(a, self.state)
        if not data or not data.get("simulation_id"):
            d.call_slots.release()
            return False
        self.voice = VoiceSession(data["simulation_id"], turns=0, started_at=d.clock.now())
        self.calls_made += 1
        self._call_over = False
        self._read_turn_response(data, count=False)  # the greeting is the first customer turn
        return True

    def _read_turn_response(self, data: Any, count: bool = True) -> None:
        """A turn (or start) response carries the customer's next line in `next`, and the
        session state. Only `in_progress` is a live call: `follow_up_requested`,
        `completed`, … mean the customer has finished talking (run v0.2: both personas
        ended with "please send the details by e-mail")."""
        if count:
            self.voice.turns += 1
        d = data if isinstance(data, dict) else {}
        nxt = d.get("next") or {}
        if nxt.get("text") and nxt.get("speaker", "customer") == "customer":
            self._voice_next = (nxt["text"], nxt.get("turn_id"))
        state = d.get("state")
        self._server_ended = bool(d.get("ended_at")) or state == "completed"
        self._call_over = self._server_ended or (state not in LIVE_STATES) or not nxt.get("text")
        if state in DISPOSITIONS:
            self._server_disposition = state
        prefs = (d.get("summary") or {}).get("extracted_prefs") or {}
        if prefs.get("follow_up_channel") in ("whatsapp", "email"):
            self.server_pref_channel = prefs["follow_up_channel"]

    async def _drain_call(self) -> None:
        """Run the call turn by turn: customer line → engine → our line, until it ends.
        The customer's last line is never dropped: after the call it is answered in
        writing, on the channel they asked for, together with the call recap."""
        while self.voice is not None:
            if self._voice_next is None:
                await self._finish_call(None)
                return
            text, ref = self._voice_next
            self._voice_next = None
            self._turn("voice", "inbound", text, ref)
            if self._call_over or self._should_end():
                await self._finish_call((text, ref))
                return
            before = self.voice.turns
            await self.on_customer_text(text, "voice", ref)
            if self.voice and self.voice.turns == before and self._voice_next is None:
                await self._finish_call(None)  # we had nothing to say on the call
                return

    def _should_end(self) -> bool:
        v, r = self.voice, self.last
        if v.turns >= self.d.voice_max_turns:
            return True
        if (self.d.clock.now() - v.started_at).total_seconds() >= self.d.voice_max_s:
            return True
        if r is None:
            return False
        if r.phase in (Phase.LOST, Phase.STOP):
            return True
        if r.phase == Phase.DONE:
            asked = "suggest_matchmaking" in self._last_said
            return not asked and self.state.convo.booking_announced
        return False

    def _disposition(self) -> str:
        if self._server_disposition:
            return self._server_disposition
        r = self.last
        return DISPOSITION.get(r.phase, "follow_up_requested") if r else "follow_up_requested"

    async def _finish_call(self, final_line: tuple[str, str | None] | None) -> None:
        d, v = self.d, self.voice
        if v is None:
            return
        disposition = self._disposition()
        self.voice, self._voice_next = None, None
        try:
            if not self._server_ended:
                a = EndCall(self.lead_id, v.simulation_id, disposition)
                if (await d.executor.check(a, self.state)).allowed:
                    await d.executor.execute(a, self.state)
        finally:
            d.call_slots.release()
            self._server_disposition = None
        await self._log_call_summary(v, disposition)
        if self.last and self.last.phase in (Phase.STOP, Phase.LOST):
            return
        if self._quiet_after_call:
            self._quiet_after_call = False
            self.follow_up_at = None
            return
        self._post_call = self._recap_args()
        if final_line:  # answer their last words in writing; the recap rides along
            text, ref = final_line
            await self.on_customer_text(text, "voice", ref)
        if self._post_call is not None:  # nothing to answer: send the recap alone
            await self._recap()

    async def _end_call(self, disposition: str) -> None:
        """Hang up now (opt-out during a call). Phase STOP/LOST means no recap."""
        self._server_disposition = disposition
        await self._finish_call(None)

    def call_summary(self, v: VoiceSession, disposition: str) -> str:
        """Deterministic CRM call summary from engine state (sc_13: call_summary activity)."""
        p, c = self.state.profile, self.state.commerce
        r = self.last
        parts = [
            f"AI voice call {v.simulation_id}: {v.turns} agent turns, disposition {disposition}."
        ]
        if p.roles and p.role_confirmed:
            parts.append(f"Role: {', '.join(p.roles.value)}.")
        goals = p.goal_list() + p.goals_other
        if goals:
            parts.append(f"Goals: {', '.join(goals)}.")
        if p.budget and p.budget.source == "customer":
            parts.append(f"Budget: {p.budget.value} USD (stated).")
        if p.objections:
            parts.append(
                "Objections: "
                + ", ".join(f"{k} ({st})" for k, st in sorted(p.objections.items()))
                + "."
            )
        q = c.presented()
        if c.order:
            parts.append(f"Order {c.order.order_id} ({c.order.state}) for {c.order.tier_id}.")
        elif q:
            parts.append(f"Offered {q.tier_id} at {q.final_price} USD (quote {q.quote_id}).")
        if r:
            parts.append(f"Next: {r.phase.value}; open: {', '.join(r.rec.need) or 'none'}.")
        return " ".join(parts)[:4000]

    async def _log_call_summary(self, v: VoiceSession, disposition: str) -> None:
        d = self.d
        a = LogActivity(self.lead_id, "call_summary", self.call_summary(v, disposition))
        if (await d.executor.check(a, self.state)).allowed:
            await d.executor.execute(a, self.state)

    def _recap_args(self) -> dict:
        r, c = self.last, self.state.commerce
        q = c.presented()
        return {
            "phase": r.phase.value if r else None,
            "offer": {
                "tier_name": self.d.knowledge.catalog.tiers[q.tier_id].name,
                "final_price_usd": str(q.final_price) if q.final_price is not None else None,
                "campaign_code": q.campaign_code,
            }
            if q and not c.order
            else None,
            "order": c.order.model_dump(mode="json") if c.order else None,
            # Only what we still mean to ask: an asked-and-ignored slot is not news to
            # the customer ("we haven't clarified your role yet", run v0.4).
            "open_questions": [
                n for n in (r.rec.need if r else []) if n not in self.state.convo.asked_slots
            ],
        }

    async def _recap(self) -> None:
        """sc_13: one written follow-up after the call, on the channel they prefer
        (else WhatsApp), with the same context. Not one per channel (run v0.2 sent
        WhatsApp + e-mail and then answered "thanks" on both)."""
        ch = next(
            (
                c
                for c in (self.preferred_channel(), "whatsapp", "email")
                if c in self.allowed_channels() and c != "voice"
            ),
            None,
        )
        if ch is None:
            self._post_call = None
            return
        r = self.last
        purpose = "service" if r and r.phase == Phase.DONE else "sales"
        sent = await self._say([], ch, purpose)  # _say prepends the call_recap move
        self._post_call = None
        if sent is not None:
            cat = self.d.knowledge.catalog
            self.state = step(self.state, sent, cat, self.d.tuning, self.d.clock.now()).state

    # ---------------------------------------------------------------- misc

    def talk(self, channel: str, recap: bool = False) -> TalkContext:
        p = self.state.profile
        recent = [
            f"{'customer' if t.direction == 'inbound' else 'agent'}[{t.channel}]: {t.text}"
            for t in self.d.store.transcript(self.lead_id, 20)
        ]
        known = {
            "roles": p.roles.value if p.roles and p.role_confirmed else None,
            "goals": p.goal_list() + p.goals_other,
            "budget_usd": str(p.budget.value)
            if p.budget and p.budget.source == "customer"
            else None,
            "objections_answered": [k for k, v in p.objections.items() if v == "addressed"],
            "evidence": p.evidence.value if p.evidence else None,
        }
        lead = self.d.knowledge.leads.get(self.lead_id, {})
        lang = talk_language(self.state, lead, channel, recap=recap)
        return TalkContext(channel, lang, self.d.knowledge.fact_sheet, recent, known)

    def _turn(
        self,
        channel: str,
        direction: str,
        text: str,
        ref: str | None,
        thread: str | None = None,
        at: str | None = None,
    ) -> None:
        self.d.store.add_turn(
            Turn(
                self.lead_id,
                channel,
                direction,
                text,
                at or self.d.clock.iso(),
                ref_id=ref,
                thread_id=thread,
            )
        )

    def _schedule(self, r: StepResult) -> None:
        if self._retry_at is not None:  # nothing was said: retry soon, not in 24 h
            self.follow_up_at, self._retry_at = self._retry_at, None
        elif r.plan.follow_up_in_s:
            when = self.d.clock.now() + timedelta(seconds=r.plan.follow_up_in_s)
            self.follow_up_at = self.d.clock.iso(when)
        elif r.phase in (Phase.DONE, Phase.LOST, Phase.STOP):
            self.follow_up_at = None

    async def _sync_run_state(self) -> None:
        k, s = self.d.knowledge, self.state
        stage = k.deal_stage(self.lead_id)
        if stage and stage != s.deal_stage:
            if stage in ("booked", "not_interested") or (
                stage in STAGES
                and s.deal_stage in STAGES
                and STAGES.index(stage) > STAGES.index(s.deal_stage)
            ):
                s.deal_stage = stage
        if k.permissions(self.lead_id).get("opted_out_all") and not s.convo.opted_out_all:
            await self.process(OptOut(scope="all"))
