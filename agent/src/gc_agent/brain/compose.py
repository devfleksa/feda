"""Compose: engine moves → the text for one channel, in the customer's language.
Prompt: ``agent/prompts/compose.v2.md``. The policy guard checks every draft; its
feedback comes back here for a rewrite, and a safe template is the last resort."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from gc_agent.brain.llm import LLMClient, LLMError
from gc_agent.engine import LeadState, Move
from gc_agent.orchestrator.ports import Composed, TalkContext

log = logging.getLogger(__name__)
PROMPTS = Path(__file__).resolve().parents[3] / "prompts"
PROMPT_VERSION = "compose.v2"

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "subject": {"type": ["string", "null"]}},
    "required": ["text", "subject"],
    "additionalProperties": False,
}


class LLMComposer:
    def __init__(self, llm: LLMClient, prompt: str | None = None) -> None:
        self.llm = llm
        self.system = prompt or (PROMPTS / f"{PROMPT_VERSION}.md").read_text()

    async def compose(
        self,
        moves: list[Move],
        state: LeadState,
        talk: TalkContext,
        feedback: str | None = None,
    ) -> Composed:
        payload = {
            "channel": talk.channel,
            "language": talk.language,
            "moves": [{"kind": m.kind, "args": m.args} for m in moves],
            "known": talk.known,
            "recent": talk.recent[-12:],
            "facts": talk.facts,
        }
        if feedback:
            payload["feedback"] = feedback
        user = json.dumps(payload, ensure_ascii=False, default=str)
        try:
            out = await self.llm.complete_json(self.system, user, json_schema=SCHEMA)
        except LLMError as e:
            log.warning("compose failed for %s: %s", state.lead_id, e)
            # An empty draft makes the guard fall back to its safe template.
            return Composed("", None)
        text = (out.get("text") or "").strip()
        subject = (out.get("subject") or None) if talk.channel == "email" else None
        return Composed(text, subject)
