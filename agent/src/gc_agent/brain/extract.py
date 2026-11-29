"""Extract: customer text → ``engine.Observation`` (the engine never reads raw text).
Prompt: ``agent/prompts/extract.v3.md``. On LLM failure returns a neutral observation,
so the engine asks a clarifying question instead of guessing."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import ValidationError

from gc_agent.brain.llm import LLMClient, LLMError
from gc_agent.engine import LeadState, Observation
from gc_agent.engine.tuning import GOALS, OBJECTIONS, ROLES
from gc_agent.orchestrator.ports import TalkContext

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).resolve().parents[3] / "prompts"
PROMPT_VERSION = "extract.v3"
TIERS = ["pass_founder", "pass_investor", "pass_community", "pass_student"]

SCHEMA = {
    "type": "object",
    "properties": {
        "roles": {"type": "array", "items": {"type": "string", "enum": list(ROLES)}},
        "goals": {"type": "array", "items": {"type": "string", "enum": list(GOALS)}},
        "goals_other": {"type": "array", "items": {"type": "string"}},
        "goals_none": {"type": "boolean"},
        "budget_usd": {"type": ["number", "null"]},
        "price_sensitivity": {"type": ["string", "null"], "enum": ["low", "medium", "high", None]},
        "seats": {"type": ["integer", "null"]},
        "evidence": {"type": ["string", "null"]},
        "objections": {"type": "array", "items": {"type": "string", "enum": list(OBJECTIONS)}},
        "requested_tier": {"type": ["string", "null"], "enum": [*TIERS, None]},
        "questions": {"type": "array", "items": {"type": "string"}},
        "intent": {
            "type": "string",
            "enum": ["accept", "decline", "defer", "question", "objection", "info", "other"],
        },
        "accepts": {"type": "boolean"},
        "asks_price": {"type": "boolean"},
        "wants_details": {"type": "boolean"},
        "closing": {"type": "boolean"},
        "language": {"type": "string", "enum": ["tr", "en", "mixed"]},
        "preferred_channel": {
            "type": ["string", "null"],
            "enum": ["whatsapp", "email", "voice", None],
        },
    },
}
SCHEMA["required"] = list(SCHEMA["properties"])
SCHEMA["additionalProperties"] = False


def offer_on_table(state: LeadState) -> dict | None:
    q = state.commerce.presented()
    if q is None:
        return None
    return {
        "tier_id": q.tier_id,
        "final_price_usd": str(q.final_price) if q.final_price is not None else None,
        "campaign_code": q.campaign_code,
    }


class LLMExtractor:
    def __init__(self, llm: LLMClient, prompt: str | None = None) -> None:
        self.llm = llm
        self.system = prompt or (PROMPTS / f"{PROMPT_VERSION}.md").read_text()
        self.prompt_version = PROMPT_VERSION

    async def extract(self, text: str, state: LeadState, talk: TalkContext) -> Observation:
        user = json.dumps(
            {
                "customer_text": text,
                "channel": talk.channel,
                "recent": talk.recent[-10:],
                "known": talk.known,
                "offer_on_table": offer_on_table(state),
            },
            ensure_ascii=False,
        )
        try:
            out = await self.llm.complete_json(self.system, user, json_schema=SCHEMA)
        except LLMError as e:
            log.warning("extract failed for %s: %s", state.lead_id, e)
            return Observation.degraded()
        out = {k: v for k, v in out.items() if v is not None}
        try:
            return Observation.model_validate(out)
        except ValidationError as e:
            log.warning("extract output invalid for %s: %s", state.lead_id, e)
            safe = {k: out[k] for k in ("questions", "intent", "objections") if k in out}
            try:
                return Observation.degraded(**safe)
            except ValidationError:
                return Observation.degraded()
