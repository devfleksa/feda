"""Live event knowledge plus run-state consent, shared by all lead workers.

Since 2026-11-29 the lead endpoints no longer carry permissions or deal_stage;
``GET /runs/{id}/state`` is the only source (api-notes). The guard demands
permissions fresher than ``max_permission_age_s``, so contact actions refresh it."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from gc_agent.engine import Catalog
from gc_agent.orchestrator.clock import RunClock
from gc_agent.policy.context import CampaignInfo, SlotInfo, TicketInfo, build_fact_sheet


def _rows(x: Any) -> list[dict]:
    if isinstance(x, dict):
        x = x.get("data", x.get("items", []))
    return list(x or [])


def agenda_lines(agenda: list[dict], slots: list[dict]) -> str:
    """Sessions and meeting slots as grounded facts (Jev flagged real seat counts as
    ungrounded when the fact sheet lacked them, run v0.1). Times Europe/Istanbul."""
    out = []
    for a in agenda:
        tag = " (application only)" if a.get("status") == "application_required" else ""
        out.append(
            f"Session {a.get('id')}: {a.get('title')} | {a.get('date')} {a.get('start')}-"
            f"{a.get('end')} Istanbul | {a.get('track')} | access: "
            f"{', '.join(a.get('access') or [])} | registered {a.get('registered')} of "
            f"{a.get('capacity')}{tag}"
        )
    for s in slots:
        out.append(
            f"Meeting slot {s.get('id')}: {s.get('type')} | {s.get('date')} "
            f"{s.get('start_time')} Istanbul | {s.get('available')} of {s.get('capacity')} "
            "places free | request only, organiser approval required"
        )
    return "\n".join(out)


class Knowledge:
    def __init__(self) -> None:
        self.run_id: str | None = None
        self.business_version: int | None = None
        self.catalog: Catalog | None = None
        self.tickets: dict[str, TicketInfo] = {}
        self.campaigns: list[CampaignInfo] = []
        self.slots: dict[str, SlotInfo] = {}
        self.fact_sheet: str = ""
        self.leads: dict[str, dict] = {}  # GET /leads (profile fields)
        self.run_leads: dict[str, dict] = {}  # /runs/{id}/state leads[] (stage, permissions)
        self.run_state_at: datetime | None = None  # run clock time of that read
        self._lock = asyncio.Lock()

    async def load(self, api: Any, clock: RunClock) -> None:
        run = await api.current_run()
        clock.set_from_run(run)
        self.run_id = run.get("run_id") or run.get("id")
        self.business_version = run.get("business_version")
        tickets, campaigns = await api.tickets(), await api.campaigns()
        agenda, slots = await api.agenda(), await api.meeting_slots()
        event, policies = await api.event_info(), await api.policies()
        self.catalog = Catalog.from_api(tickets, agenda, slots, campaigns, self.business_version)
        self.tickets = {t["id"]: TicketInfo.from_api(t) for t in _rows(tickets)}
        self.campaigns = [CampaignInfo.from_api(c) for c in _rows(campaigns)]
        self.slots = {
            s["id"]: SlotInfo(s["id"], int(s.get("available") or 0), s.get("type", ""))
            for s in _rows(slots)
        }
        self.fact_sheet = build_fact_sheet(event, _rows(tickets), _rows(campaigns), policies)
        self.fact_sheet += "\n" + agenda_lines(_rows(agenda), _rows(slots))
        self.leads = {lead["id"]: lead for lead in await api.list_leads()}
        await self.refresh_run_state(api, clock, max_age_s=0)

    async def refresh_run_state(self, api: Any, clock: RunClock, max_age_s: float = 60) -> None:
        async with self._lock:
            now = clock.now()
            if self.run_state_at and (now - self.run_state_at).total_seconds() < max_age_s:
                return
            rs = await api.run_state(self.run_id)
            self.run_leads = {x["lead_id"]: x for x in rs.get("leads") or []}
            for a in rs.get("availability") or []:
                tid = a.get("tier_id")
                if self.catalog and tid in self.catalog.tiers:
                    self.catalog.tiers[tid].available = a.get("available")
                    self.catalog.tiers[tid].state = a.get("state", "open")
                if tid in self.tickets:
                    self.tickets[tid].available = a.get("available")
                    self.tickets[tid].state = a.get("state", "open")
            self.run_state_at = clock.now()

    def permissions(self, lead_id: str) -> dict:
        return dict((self.run_leads.get(lead_id) or {}).get("permissions") or {})

    def deal_stage(self, lead_id: str) -> str | None:
        return (self.run_leads.get(lead_id) or {}).get("deal_stage")

    def version(self, lead_id: str) -> int | None:
        return (self.run_leads.get(lead_id) or {}).get("version")
