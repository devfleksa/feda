"""Runs one action: guard check → outbox row → API call → engine signal.

Keys are deterministic per business action (``idem_key``), so a retry, even after a
crash, replays instead of duplicating. A confirm that times out is recovered by
reading ``GET /orders?lead_id=`` (the order may exist although the response was lost)."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Any

import httpx

from gc_agent.api.client import ApiError, idem_key
from gc_agent.engine import LeadState
from gc_agent.engine.step import (
    ConfirmFailed,
    CrmPatched,
    EligibilityUpdate,
    HoldCreated,
    HoldFailed,
    MatchmakingRequested,
    OrderConfirmed,
    QuoteCreated,
    QuoteFailed,
)
from gc_agent.orchestrator.clock import RunClock
from gc_agent.orchestrator.context import guard_context
from gc_agent.orchestrator.knowledge import Knowledge
from gc_agent.policy.actions import (
    CONTACT_ACTIONS,
    Action,
    ConfirmOrder,
    CreateHold,
    CreateQuote,
    EndCall,
    LogActivity,
    PatchLead,
    RequestEligibility,
    RequestMatchmaking,
    SendMessage,
    StartCall,
    VoiceTurn,
)
from gc_agent.policy.context import VoiceSession
from gc_agent.policy.guard import PolicyGuard, Verdict

log = logging.getLogger(__name__)
ACTIVE_ORDER_STATES = {"confirmed_mock", "pending_approval"}


class Executor:
    def __init__(
        self, api: Any, guard: PolicyGuard, store: Any, knowledge: Knowledge, clock: RunClock
    ) -> None:
        self.api, self.guard, self.store, self.k, self.clock = api, guard, store, knowledge, clock

    # ------------------------------------------------------------------ keys

    def key(self, a: Action, state: LeadState, n: int = 0) -> str:
        g, lid, seq = self.store.generation, a.lead_id, state.seq
        if isinstance(a, CreateQuote):
            return idem_key("quote", g, lid, a.tier_id, a.quantity, a.campaign_code or "-", seq)
        if isinstance(a, CreateHold):
            return idem_key("hold", g, lid, a.quote_id, seq)
        if isinstance(a, ConfirmOrder):  # one per (quote, hold): the one-order guarantee
            return idem_key("confirm", g, lid, a.quote_id, a.hold_id)
        if isinstance(a, RequestEligibility):
            return idem_key("eligibility", g, lid, a.tier_id)
        if isinstance(a, RequestMatchmaking):
            return idem_key("matchmaking", g, lid, a.slot_id)
        if isinstance(a, PatchLead):
            return idem_key("patch", g, lid, seq, json.dumps(a.fields, sort_keys=True), n)
        if isinstance(a, SendMessage):
            return idem_key("message", g, lid, a.channel, seq, n)
        if isinstance(a, StartCall):
            return idem_key("call", g, lid, seq)
        if isinstance(a, VoiceTurn):
            return idem_key("turn", g, a.simulation_id, seq, n)
        if isinstance(a, EndCall):
            return idem_key("endcall", g, a.simulation_id)
        if isinstance(a, LogActivity):
            return idem_key("activity", g, lid, a.type, seq)
        return idem_key(a.kind, g, lid, seq, n)

    def _pending_confirm(self, lead_id: str, key: str) -> bool:
        return any(
            x.status == "pending" and x.idempotency_key != key
            for x in self.store.lead_actions(lead_id, "confirm_order")
        )

    # ----------------------------------------------------------------- guard

    async def check(
        self,
        a: Action,
        state: LeadState,
        *,
        voice: VoiceSession | None = None,
        recent: list[str] | None = None,
        extra_facts: dict | None = None,
    ) -> Verdict:
        if isinstance(a, (SendMessage, StartCall)):
            await self.k.refresh_run_state(self.api, self.clock, max_age_s=60)
        ctx = guard_context(
            state,
            self.k,
            self.clock.now(),
            voice=voice,
            recent=recent,
            pending_confirm=self._pending_confirm(a.lead_id, self.key(a, state)),
            extra_facts=extra_facts,
        )
        v = await self.guard.check(a, ctx)
        self.store.log_guard(v.as_log(), getattr(a, "text", None))
        if not v.allowed:
            log.info("guard %s %s %s: %s", v.decision, a.kind, a.lead_id, v.violations)
        return v

    # --------------------------------------------------------------- execute

    async def execute(self, a: Action, state: LeadState, n: int = 0) -> tuple[Any, Any]:
        """Call the API for an action the guard already allowed.
        Returns (engine signal or None, raw response or None)."""
        key = self.key(a, state, n)
        row = self.store.begin_action(key, a.kind, a.lead_id, request=asdict(a))
        if row.done:
            return self._ok(a, row.response), row.response
        try:
            data = await self._call(a, key)
        except ApiError as e:
            if isinstance(a, ConfirmOrder) and (e.retryable or e.status >= 500):
                return await self._recover_confirm(a, key, str(e))
            self.store.fail_action(key, str(e), final=not e.retryable)
            log.warning("api %s %s failed: %s", a.kind, a.lead_id, e)
            return self._failed(a, e), None
        except (httpx.TimeoutException, httpx.TransportError) as e:
            if isinstance(a, ConfirmOrder):
                return await self._recover_confirm(a, key, repr(e))
            self.store.fail_action(key, repr(e), final=False)
            log.warning("api %s %s transport error: %r", a.kind, a.lead_id, e)
            return None, None
        self.store.finish_action(key, data)
        return self._ok(a, data), data

    async def _recover_confirm(self, a: ConfirmOrder, key: str, err: str) -> tuple[Any, Any]:
        """The order may be committed although the response was lost: look before retrying."""
        try:
            orders = await self.api.list_orders(a.lead_id)
        except Exception as e:  # noqa: BLE001 - recovery must not crash the worker
            self.store.fail_action(key, f"{err}; list_orders failed: {e!r}", final=False)
            return None, None
        mine = [o for o in orders if o.get("state") in ACTIVE_ORDER_STATES]
        if mine:
            o = {**mine[0], "quote_id": mine[0].get("quote_id") or a.quote_id}
            self.store.finish_action(key, o)
            return OrderConfirmed(order=o), o
        self.store.fail_action(key, err, final=False)  # retry later with the same key
        return None, None

    async def _call(self, a: Action, key: str) -> Any:
        api = self.api
        if isinstance(a, CreateQuote):
            return await api.create_quote(
                a.lead_id, a.tier_id, key=key, quantity=a.quantity, campaign_code=a.campaign_code
            )
        if isinstance(a, CreateHold):
            return await api.create_hold(a.quote_id, key=key)
        if isinstance(a, ConfirmOrder):
            return await api.confirm_order(
                a.quote_id, a.hold_id, key=key, approval_id=a.approval_id
            )
        if isinstance(a, RequestEligibility):
            return await api.create_eligibility_request(a.lead_id, a.tier_id, key=key, note=a.note)
        if isinstance(a, RequestMatchmaking):
            return await api.create_matchmaking_request(a.lead_id, a.slot_id, key=key, note=a.note)
        if isinstance(a, PatchLead):
            return await api.update_lead(a.lead_id, a.fields, if_match=a.if_match, key=key)
        if isinstance(a, SendMessage):
            return await api.send_message(
                a.lead_id,
                a.channel,
                a.text,
                key=key,
                subject=a.subject,
                thread_id=a.thread_id,
                in_reply_to=a.in_reply_to,
            )
        if isinstance(a, StartCall):
            return await api.start_simulation(a.lead_id, key=key, scenario_id=a.scenario_id)
        if isinstance(a, VoiceTurn):
            return await api.simulation_turn(a.simulation_id, a.text, key=key)
        if isinstance(a, EndCall):
            return await api.end_simulation(a.simulation_id, a.disposition, key=key)
        if isinstance(a, LogActivity):
            return await api.create_activity(a.lead_id, a.type, a.summary, key=key)
        raise NotImplementedError(a.kind)

    # ------------------------------------------------------------- results

    @staticmethod
    def _ok(a: Action, data: Any) -> Any:
        d = data if isinstance(data, dict) else {}
        if isinstance(a, CreateQuote):
            return QuoteCreated(quote=d)
        if isinstance(a, CreateHold):
            return HoldCreated(hold={**d, "quote_id": d.get("quote_id") or a.quote_id})
        if isinstance(a, ConfirmOrder):
            return OrderConfirmed(order={**d, "quote_id": d.get("quote_id") or a.quote_id})
        if isinstance(a, RequestEligibility):
            st = d.get("state") or d.get("status")
            status = st if st in ("approved", "rejected") else "requested"
            return EligibilityUpdate(tier_id=a.tier_id, status=status)
        if isinstance(a, RequestMatchmaking):
            return MatchmakingRequested(slot_id=a.slot_id)
        if isinstance(a, PatchLead):
            return CrmPatched(fields=a.fields)
        return None  # contact actions: the worker builds MessageSent / reads the turn

    @staticmethod
    def _failed(a: Action, e: ApiError) -> Any:
        if isinstance(a, CreateQuote):
            code = a.campaign_code if isinstance(a.campaign_code, str) else None
            return QuoteFailed(tier_id=a.tier_id, code=e.code, campaign_code=code)
        if isinstance(a, CreateHold):
            return HoldFailed(code=e.code)
        if isinstance(a, ConfirmOrder):
            return ConfirmFailed(code=e.code)
        if isinstance(a, RequestEligibility) and e.status == 409:
            return EligibilityUpdate(tier_id=a.tier_id, status="requested")
        return None


def is_contact(a: Action) -> bool:
    return isinstance(a, CONTACT_ACTIONS)
