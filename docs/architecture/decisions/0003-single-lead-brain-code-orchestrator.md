# ADR-0003: Single per-lead brain, code orchestrator, policy guard

- **Status:** Proposed (open for team discussion)
- **Date:** 2026-11-28

## Context

- Scoring includes `context_retained`, `bilingual_context_retained` and `simulated_call_handoff`. Budget, role and goal must survive voice → WhatsApp → e-mail without being re-asked.
- The hard rules (server prices, no guarantees, consent, approval before order, one order) are scored as binary assertions. A single LLM slip fails a scenario.
- Jury criteria reward technical depth (idempotency, recovery, cross-channel state) and scalability (dedupe, backpressure, 429 handling).

The first team idea was one LLM agent per channel plus an LLM orchestrator.

## Decision

- **One memory and decision-maker per lead** (`LeadContext` + brain). Channels are thin adapters for format and I/O with no memory of their own. *(Amended 2026-11-29: there is no separate `channels` package; channel I/O lives in `orchestrator/worker.py` and `executor.py`. The principle is unchanged. ADR-0008 moved "decide" from the LLM to the code engine.)*
- **The orchestrator is deterministic code:** event polling, dedupe, a per-lead serial queue, and a run-clock scheduler.
- **The LLM** does three bounded jobs: extract facts, decide among allowed actions, and compose text.
- **A policy guard** is code between the brain and the API. Every outbound action passes through it.

## Alternatives considered

- **Per-channel agents:** each would hold partial context, so they would re-ask questions across channels. That fails sc_04, sc_08 and sc_13.
- **LLM orchestrator:** non-deterministic, slower and costlier. It makes retries and idempotency hard to reason about.

## Consequences

- The rules hold even if the LLM misbehaves, which is good for Product Functionality and AI Implementation.
- Channel-specific style (voice brevity, e-mail threading) lives in prompts and adapters, not in separate agents.
- If this is accepted, update `overview.md` status to accepted.
