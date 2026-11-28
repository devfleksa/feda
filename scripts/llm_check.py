"""Live check of the LLM setup from .env (OpenRouter / OpenAI, or Codex subscription).

Usage:  uv run python scripts/llm_check.py [model ...]
With no args it tests the configured LLM_PROVIDER (openai: OPENAI_MODEL + fallbacks;
codex: CODEX_MODEL + fallbacks, then the API key if one is set).
With args it tests each given model on its own, so you can compare models. Prefix a
model with ``codex:`` to run it through the local codex CLI, e.g. ``codex:gpt-5.6-luna``.

Checks per model: a plain reply, a bilingual TR/EN fact extraction as JSON, and the
latency of 3 short "voice turn" replies (must be well under 60 s; aim for < 10 s).
Sends only synthetic text. Never sends sandbox or lead data.
"""

import asyncio
import statistics
import sys
import time

from gc_agent.brain.codex import CodexClient
from gc_agent.brain.llm import LLMCall, OpenAIClient, make_llm
from gc_agent.config import get_settings

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "language": {"type": "string", "enum": ["tr", "en", "mixed"]},
        "segment": {
            "type": ["string", "null"],
            "enum": ["founder", "investor", "operator", "student", None],
        },
        "budget_usd": {"type": ["number", "null"]},
        "objection": {"type": ["string", "null"]},
        "says_yes_to_offer": {"type": "boolean"},
    },
    "required": ["language", "segment", "budget_usd", "objection", "says_yes_to_offer"],
}
EXTRACT_MSG = (
    "Merhaba, ben New York'ta bir startup founder'ıyım. Budget'ım around $300, "
    "ama Istanbul'a uçmak worth it mi emin değilim."
)
EXPECT = {"segment": "founder", "budget_usd": 300, "says_yes_to_offer": False}

VOICE_SYS = (
    "You are a friendly sales agent on a phone call for a (fictional) Istanbul startup "
    "event. Reply in 1-2 short sentences, in the customer's language."
)
VOICE_TURNS = ["Hello, who is this?", "Bu etkinlik ne zaman?", "Sounds interesting, tell me more."]


def _hook_all(client, hook) -> None:
    for c in getattr(client, "clients", [client]):
        c.on_call = hook


async def check(client) -> bool:
    used: list[LLMCall] = []
    _hook_all(client, used.append)
    ok = True

    t0 = time.monotonic()
    try:
        text = await client.complete("Reply with exactly: pong", "ping")
        print(f"  plain      : {time.monotonic() - t0:5.1f}s  -> {text[:60]!r}")
    except Exception as e:
        print(f"  plain      : FAILED {e}")
        return False

    t0 = time.monotonic()
    try:
        facts = await client.complete_json(
            "Extract facts from the customer's message. Use null when unknown.",
            EXTRACT_MSG,
            json_schema=EXTRACT_SCHEMA,
        )
        mode = used[-1].mode
        wrong = {k: facts.get(k) for k, v in EXPECT.items() if facts.get(k) != v}
        print(f"  json ({mode:11}): {time.monotonic() - t0:5.1f}s  -> {facts}")
        if wrong:
            ok = False
            print(f"    !! wrong fields: {wrong} (expected {EXPECT})")
    except Exception as e:
        ok = False
        print(f"  json       : FAILED {e}")

    lat = []
    for turn in VOICE_TURNS:
        t0 = time.monotonic()
        try:
            reply = await client.complete(VOICE_SYS, turn)
            lat.append(time.monotonic() - t0)
            print(f"  voice turn : {lat[-1]:5.1f}s  {turn!r} -> {reply[:80]!r}")
        except Exception as e:
            ok = False
            print(f"  voice turn : FAILED {e}")
    if lat:
        print(f"  voice p50 {statistics.median(lat):.1f}s, max {max(lat):.1f}s")
        if max(lat) > 20:
            ok = False
            print("    !! too slow for voice (60 s silence limit, plus API time)")
    models_used = sorted({c.model for c in used if c.ok})
    print(f"  models that answered: {models_used}")
    return ok


def _label(c) -> str:
    if hasattr(c, "clients"):
        return " -> ".join(_label(x) for x in c.clients)
    name = ("codex:" if isinstance(c, CodexClient) else "") + c.model
    return name + (f" (+ fallbacks {list(c.fallback_models)})" if c.fallback_models else "")


async def main(argv: list[str]) -> int:
    s = get_settings()
    clients = []
    for m in argv:
        if m.startswith("codex:"):
            clients.append(CodexClient(model=m.removeprefix("codex:"), timeout_s=s.codex_timeout_s))
        else:
            if not s.openai_api_key:
                print("OPENAI_API_KEY is empty: put your OpenRouter key in .env (see .env.example)")
                return 1
            clients.append(
                OpenAIClient(
                    model=m,
                    api_key=s.openai_api_key,
                    base_url=s.openai_base_url or None,
                    timeout_s=s.llm_timeout_s,
                )
            )
    if not argv:
        try:
            clients = [make_llm(s)]
        except ValueError as e:
            print(f"LLM config problem: {e} (see .env.example)")
            return 1
    print(f"provider: {s.llm_provider}  endpoint: {s.openai_base_url or 'OpenAI default'}")
    results = {}
    for c in clients:
        label = _label(c)
        print(f"\n== {label}")
        results[label] = await check(c)
    print("\nsummary:", {m: "OK" if r else "PROBLEMS" for m, r in results.items()})
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
