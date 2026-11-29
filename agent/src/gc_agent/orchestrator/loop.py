"""The orchestrator: plain code, no LLM.

    Poller     GET /events → store.add_events (dedupe by event_id) → lead inbox
    Scheduler  store.leads_due(run clock) → Tick into the lead inbox
    Workers    one serial worker per lead (engine.step + executor + compose)

Backpressure: ``lead_slots`` caps how many leads work at once, ``call_slots`` how
many voice calls run in parallel, ``llm_slots`` concurrent LLM calls. The API client
already honours 429/503 Retry-After."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from gc_agent.engine import Tuning
from gc_agent.engine.state import Order
from gc_agent.orchestrator.clock import RunClock
from gc_agent.orchestrator.executor import Executor
from gc_agent.orchestrator.knowledge import Knowledge
from gc_agent.orchestrator.ports import Composer, Extractor
from gc_agent.orchestrator.worker import Deps, LeadWorker
from gc_agent.policy.guard import PolicyGuard

log = logging.getLogger(__name__)
STAGE_PRIORITY = {"proposal_sent": 0, "qualified": 1, "interested": 2, "contacted": 3, "new": 4}


class Orchestrator:
    def __init__(
        self,
        api: Any,
        store: Any,
        guard: PolicyGuard,
        extractor: Extractor,
        composer: Composer,
        *,
        tuning: Tuning | None = None,
        clock: RunClock | None = None,
        max_parallel_leads: int = 12,  # a lead on a call holds its slot for the call
        max_calls: int = 3,
        max_llm: int = 10,  # run v0.3: 4 slots → ~8 s LLM calls queued; ~10 min floor
        outreach: bool = True,
        outreach_leads: set[str] | None = None,  # only these get openers (None = all)
        tick_s: float = 2.0,
        scenario_personas: dict[str, str] | None = None,
    ) -> None:
        self.api, self.store, self.guard = api, store, guard
        self.clock = clock or RunClock()
        self.k = Knowledge()
        self.tuning = tuning or Tuning()
        self.executor = Executor(api, guard, store, self.k, self.clock)
        self.deps = Deps(
            api=api,
            store=store,
            guard=guard,
            executor=self.executor,
            knowledge=self.k,
            clock=self.clock,
            extractor=extractor,
            composer=composer,
            tuning=self.tuning,
            call_slots=asyncio.Semaphore(max_calls),
            llm_slots=asyncio.Semaphore(max_llm),
            scenario_personas=scenario_personas,
        )
        self.lead_slots = asyncio.Semaphore(max_parallel_leads)
        self.workers: dict[str, LeadWorker] = {}
        self.outreach, self.tick_s = outreach, tick_s
        self.outreach_leads = outreach_leads
        self._poll_wait = 1.0
        self.last_activity = time.monotonic()  # last event in or lead step out
        self._busy = 0  # lead steps running right now

    # ---------------------------------------------------------------- start

    async def start(self) -> None:
        await self.k.load(self.api, self.clock)
        for lid in sorted(self.k.leads):
            self.workers[lid] = LeadWorker(lid, self.deps)
        await self._verify_bookings()
        if self.outreach:
            self._schedule_openers()
        for e in self.store.unprocessed_events(10_000):  # crashed mid-way last time
            self.dispatch(e)

    async def _verify_bookings(self) -> None:
        """/orders is the truth, not the CRM label: a lead marked booked with no active
        order is sold to normally; one with an order is never sold to again."""
        for w in self.workers.values():
            if not w.is_new or w.state.deal_stage != "booked":
                continue
            orders = await self.api.list_orders(w.lead_id)
            active = [o for o in orders if o.get("state") in ("confirmed_mock", "pending_approval")]
            if active:
                o = active[0]
                w.state.commerce.order = Order(
                    order_id=o.get("order_id") or o.get("id"),
                    quote_id=o.get("quote_id"),
                    tier_id=o.get("tier_id"),
                    state=o.get("state"),
                )
                w.state.convo.booking_announced = True  # not ours to announce
            else:
                w.state.crm_booked_without_order = True
                log.info("%s: CRM says booked but no active order: treating as open", w.lead_id)

    def _schedule_openers(self) -> None:
        """New leads get an opener now, warmest CRM stage first; never opted out or
        really booked (a CRM "booked" label without an order is not a booking)."""
        now = self.clock.now()
        new = [w for w in self.workers.values() if w.is_new]
        new.sort(key=lambda w: (STAGE_PRIORITY.get(w.state.deal_stage, 9), w.lead_id))
        for rank, w in enumerate(new):  # leads_due() orders by time: 1 ms apart = by rank
            s = w.state
            wanted = self.outreach_leads is None or w.lead_id in self.outreach_leads
            booked = s.deal_stage == "booked" and not s.crm_booked_without_order
            closed = s.convo.opted_out_all or booked or s.deal_stage == "not_interested"
            if wanted and not closed:
                w.follow_up_at = self.clock.iso(now + timedelta(milliseconds=rank))
            w.save()

    # --------------------------------------------------------------- inputs

    def dispatch(self, e: dict) -> None:
        w = self.workers.get(e.get("lead_id") or "")
        if w is None:  # run-level events (evaluation.completed, …)
            self.store.mark_event_processed(e["event_id"])
            return
        w.inbox.put_nowait(("event", e))
        self.last_activity = time.monotonic()

    async def poll_once(self) -> float:
        page = await self.api.events(after=self.store.event_cursor)
        new = self.store.add_events(page.get("data") or [], page.get("next_cursor"))
        for e in sorted(new, key=lambda x: (x.get("sequence") or 0, x.get("occurred_at") or "")):
            self.dispatch(e)
        if page.get("has_more"):
            return 0.0
        return max(0.2, (page.get("poll_after_ms") or 1000) / 1000)

    def tick_once(self) -> int:
        n = 0
        for lid in self.store.leads_due(self.clock.iso()):
            w = self.workers.get(lid)
            if w and not w.tick_queued:
                w.tick_queued = True
                w.inbox.put_nowait(("tick", None))
                n += 1
        return n

    # -------------------------------------------------------------- workers

    async def _handle(self, w: LeadWorker, item: tuple[str, Any]) -> None:
        kind, payload = item
        err = None
        self._busy += 1
        try:
            async with self.lead_slots:
                await w.handle(kind, payload)
        except Exception as e:  # noqa: BLE001 - one lead must never stop the others
            err = repr(e)
            log.exception("lead %s failed on %s", w.lead_id, kind)
        finally:
            self._busy -= 1
            self.last_activity = time.monotonic()
            if kind == "event":
                self.store.mark_event_processed(payload["event_id"], err)
            if kind == "tick":
                w.tick_queued = False

    async def _worker_loop(self, w: LeadWorker) -> None:
        while True:
            item = await w.inbox.get()
            await self._handle(w, item)

    async def pump(self) -> int:
        """Process everything queued right now, deterministically (tests, replays)."""
        n = 0
        while any(not w.inbox.empty() for w in self.workers.values()):
            for w in self.workers.values():
                while not w.inbox.empty():
                    await self._handle(w, w.inbox.get_nowait())
                    n += 1
        return n

    # ------------------------------------------------------------------ run

    def idle_for(self, horizon_s: float) -> float:
        """Seconds since the last event or lead step; 0 while anything is queued,
        running, on a call, or due within ``horizon_s`` (a call-slot retry, an opener)."""
        ws = self.workers.values()
        if self._busy or any(not w.inbox.empty() or (w.voice and w.voice.active) for w in ws):
            return 0.0
        soon = self.clock.iso(self.clock.now() + timedelta(seconds=horizon_s))
        if any(w.follow_up_at and w.follow_up_at <= soon for w in ws):
            return 0.0
        return time.monotonic() - self.last_activity

    async def _idle_watch(self, stop: asyncio.Event, idle_exit_s: float) -> None:
        while not stop.is_set():
            await asyncio.sleep(min(5.0, idle_exit_s))
            if self.idle_for(idle_exit_s) >= idle_exit_s:
                log.info("idle for %.0f s with nothing due: stopping", idle_exit_s)
                stop.set()

    async def run(self, stop: asyncio.Event | None = None, idle_exit_s: float = 0) -> None:
        """Run until ``stop`` is set, or (with ``idle_exit_s``) until nothing has
        happened and nothing is due for that many seconds."""
        await self.start()
        stop = stop or asyncio.Event()
        tasks = [asyncio.create_task(self._worker_loop(w)) for w in self.workers.values()]
        tasks += [
            asyncio.create_task(self._poller(stop)),
            asyncio.create_task(self._scheduler(stop)),
        ]
        if idle_exit_s:
            tasks.append(asyncio.create_task(self._idle_watch(stop, idle_exit_s)))
        try:
            await stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _poller(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                wait = await self.poll_once()
            except Exception:  # noqa: BLE001 - keep polling; the client already retried
                log.exception("event poll failed")
                wait = 5.0
            await asyncio.sleep(wait)

    async def _scheduler(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                self.tick_once()
                if self.k.run_id:
                    await self.k.refresh_run_state(self.api, self.clock, max_age_s=60)
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            await asyncio.sleep(self.tick_s)
