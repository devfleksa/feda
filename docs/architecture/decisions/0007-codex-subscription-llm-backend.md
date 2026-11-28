# ADR-0007: Codex (ChatGPT subscription) as an optional LLM backend

- **Status:** Proposed (implemented 2026-11-28 in `agent/src/gc_agent/brain/codex.py`; teammate to accept)
- **Date:** 2026-11-28
- **Author:** fleksa
- **Reviewer:** TBD

## Context

The OpenRouter free tier hit its account-wide daily cap (`429 free-models-per-day`), so the brain cannot run and we cannot produce `/testler` scores. We have a ChatGPT subscription with the `codex` CLI logged in. Measured on 2026-11-28: `gpt-5.6-luna` answers in ~3–5 s per call with `--output-schema` structured JSON. The default `gpt-6.1-sol` is rejected on a ChatGPT account.

## Decision

- Add `CodexClient`, which implements the same `LLMClient` protocol as `OpenAIClient` and runs one `codex exec` subprocess per call.
- Select the backend with `LLM_PROVIDER=openai|codex` through `brain.llm.make_llm()`. With `codex`, an `OPENAI_API_KEY` + `OPENAI_MODEL`, if set, become the fallback (`ChainLLM`).
- Isolate every call: `--ignore-user-config --ignore-rules --ephemeral -s read-only`, an empty temp working directory (no repo AGENTS.md), and a developer instruction never to use tools. Schemas are converted to OpenAI strict form (`to_strict_schema`). If a schema is rejected, the call falls back to schema-in-prompt.

## Alternatives considered

- Buy OpenRouter credit ($10, 1,000 free calls a day): still worth doing as the fallback for long runs. It is not a blocker for development.
- Read the Codex OAuth token and call the backend API directly: undocumented and fragile, and it bypasses the official client.

## Consequences

- We can develop and score open scenarios now, at no extra cost.
- It works only on a machine where someone is logged into Codex: our laptops, not a cloud container. Usage is bounded by the ChatGPT plan's limits.
- Calls are slower than a direct API (process start-up). Keep it to about one LLM call per voice turn.
- Every call is logged as `codex:<model>` in `llm_calls`.
