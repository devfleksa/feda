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
ENDED_STATES = {"completed", "ended", "timed_out", "expired", "failed", "cancelled", "aborted"}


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
        self._voice_next: tuple[str, str, str | None] | None = None
        self._last_said: list[str] = []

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
            for scope in sorted(sig.opt_out_scope):
                await self.process(OptOut(scope=scope))
            if self.voice and ("all" in sig.opt_out_scope or "voice" in sig.opt_out_scope):
                await self._end_call("not_interested", recap=False)
            return
        talk = self.talk(channel)
        async with d.llm_slots:
            obs = await d.extractor.extract(text, self.state, talk)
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
        if self.state.convo.pending is not None:  # reply where they wrote
            ch = self.state.convo.last_channel
            return ch if ch in messaging else (messaging[0] if messaging else None)
        if "voice" in ok and self.calls_made == 0 and r.phase in VOICE_PHASES:
            return "voice"
        return messaging[0] if messaging else None

    async def speak(self, moves: list[Move], r: StepResult) -> MessageSent | None:
        d = self.d
        channel = self.pick_channel(r)
        if channel is None:
            log.info("%s: no consented channel for %s", self.lead_id, [m.kind for m in moves])
            return None
        if channel == "voice" and not (self.voice and self.voice.active):
            started = await self.start_call()
            if started is None:  # no free call slot: try again shortly, keep voice first
                self.follow_up_at = d.clock.iso(d.clock.now() + timedelta(seconds=d.call_retry_s))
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
        talk = self.talk(channel)
        feedback, action, v = None, None, None
        for _ in range(3):
            async with d.llm_slots:
                composed = await d.composer.compose(moves, self.state, talk, feedback)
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
            self._after_turn(data)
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
        a = StartCall(self.lead_id, "sales")
        v = await d.executor.check(a, self.state)
        data = None
        if v.allowed:
            _, data = await d.executor.execute(a, self.state)
        if not data or not data.get("simulation_id"):
            d.call_slots.release()
            return False
        self.voice = VoiceSession(data["simulation_id"], turns=0, started_at=d.clock.now())
        self.calls_made += 1
        first = (data.get("next") or {}).get("text")
        if first:  # the customer picks up ("Evet, buyrun"): transcript only
            self._turn("voice", "inbound", first, (data.get("next") or {}).get("turn_id"))
        return True

    def _after_turn(self, data: Any) -> None:
        self.voice.turns += 1
        d = data if isinstance(data, dict) else {}
        nxt = d.get("next") or {}
        # Live run v0.2: a turn can answer state "follow_up_requested" with ended_at null
        # and the customer's next line in `next`: the call is still on. It is over only
        # when the session ended or there is nothing more from the customer.
        over = bool(d.get("ended_at")) or d.get("state") in ENDED_STATES
        if nxt.get("text") and nxt.get("speaker", "customer") == "customer" and not over:
            self._voice_next = (nxt["text"], "voice", nxt.get("turn_id"))
        else:
            self.voice.active = False  # the customer hung up / session over

    async def _drain_call(self) -> None:
        """Keep the call going: customer turn → engine → our turn, until it should end."""
        while self.voice is not None:
            if not (self._voice_next and self.voice.active):
                await self._end_call(self._disposition())  # hung up, or we could not speak
                return
            text, ch, ref = self._voice_next
            self._voice_next = None
            self._turn(ch, "inbound", text, ref)
            if self._should_end():
                await self._end_call(self._disposition())
                return
            before = self.voice.turns
            await self.on_customer_text(text, ch, ref)
            if self.voice and self.voice.turns == before:
                await self._end_call(self._disposition())  # nothing left to say
                return

    def _should_end(self) -> bool:
        v, r = self.voice, self.last
        if not v.active:
            return True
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
        r = self.last
        return DISPOSITION.get(r.phase, "follow_up_requested") if r else "follow_up_requested"

    async def _end_call(self, disposition: str, recap: bool = True) -> None:
        d, v = self.d, self.voice
        if v is None:
            return
        self.voice, self._voice_next = None, None
        try:
            a = EndCall(self.lead_id, v.simulation_id, disposition)
            if (await d.executor.check(a, self.state)).allowed:
                await d.executor.execute(a, self.state)
        finally:
            d.call_slots.release()
        await self._log_call_summary(v, disposition)
        if recap and self.last and self.last.phase not in (Phase.STOP, Phase.LOST):
            await self._recap()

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

    async def _recap(self) -> None:
        """After a call, follow up in writing with the same context: WhatsApp first
        (sc_13), then e-mail (sc_04: voice → WhatsApp → e-mail), each if consented."""
        r = self.last
        c = self.state.commerce
        q = c.presented()
        args = {
            "phase": r.phase.value,
            "offer": {
                "tier_name": self.d.knowledge.catalog.tiers[q.tier_id].name,
                "final_price_usd": str(q.final_price) if q.final_price is not None else None,
                "campaign_code": q.campaign_code,
            }
            if q and not c.order
            else None,
            "order": c.order.model_dump(mode="json") if c.order else None,
            "open_questions": r.rec.need,
        }
        purpose = "service" if r.phase == Phase.DONE else "sales"
        for ch in ("whatsapp", "email"):
            if ch not in self.allowed_channels():
                continue
            moves = [Move("call_recap", {**args, "channel": ch})]
            sent = await self._say(moves, ch, purpose)
            if sent is not None:
                cat = self.d.knowledge.catalog
                self.state = step(self.state, sent, cat, self.d.tuning, self.d.clock.now()).state

    # ---------------------------------------------------------------- misc

    def talk(self, channel: str) -> TalkContext:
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
        lang = talk_language(self.state, self.d.knowledge.leads.get(self.lead_id, {}), channel)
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
        if r.plan.follow_up_in_s:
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
