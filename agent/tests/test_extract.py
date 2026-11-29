"""LLMExtractor: schema output → Observation; failures become a marked, neutral fallback."""

import asyncio
import json

from gc_agent.brain.extract import LLMExtractor
from gc_agent.brain.llm import FakeLLM
from gc_agent.engine import LeadState, Tuning
from gc_agent.orchestrator.ports import TalkContext

STATE = LeadState.from_crm({"id": "lead_001"}, None, Tuning())
TALK = TalkContext(channel="whatsapp", language="tr", facts={}, recent=[], known={})


def run(replies):
    ex = LLMExtractor(FakeLLM(replies=replies), prompt="system")
    return asyncio.run(ex.extract("Evet, alıyorum.", STATE, TALK))


def test_good_output_is_not_degraded():
    obs = run([json.dumps({"intent": "accept", "accepts": True, "roles": ["founder"]})])
    assert obs.accepts and obs.roles == ["founder"] and not obs.is_degraded


def test_llm_error_gives_marked_neutral_observation():
    obs = run([])  # FakeLLM with no replies raises LLMError
    assert obs.is_degraded and obs.intent == "other" and not obs.accepts


def test_invalid_output_keeps_safe_fields_only():
    obs = run([json.dumps({"intent": "question", "questions": ["Fiyat?"], "seats": "many"})])
    assert obs.is_degraded and obs.questions == ["Fiyat?"] and obs.seats is None
