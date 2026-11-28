# ADR-0002: Python + uv, OpenAI behind a thin LLM wrapper

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

We need fast iteration on LLM prompts and eval scripts, typed models for a 54-operation API, and zero-ops local storage. OpenAI sponsors the event, so its credits are likely available. The model that plays the personas is the organizers' choice and is not ours to pick.

## Decision

- Python ≥ 3.11 managed with **uv**: httpx, pydantic v2, pydantic-settings, SQLite (stdlib), pytest, ruff.
- The agent calls LLMs only through `gc_agent.brain.llm.LLMClient`. The default implementation is OpenAI (`OPENAI_MODEL` from env). Switching provider means one new class.

## Alternatives considered

- TypeScript/Node: good for a dashboard, but weaker for eval/data scripting.
- Calling the OpenAI SDK directly everywhere: faster to start, but it locks us in and makes LLM calls hard to log and test.

## Consequences

- All LLM calls go through one place, so we can log each call (prompt, output, latency, tokens) to the `llm_calls` table and mock it in tests.
