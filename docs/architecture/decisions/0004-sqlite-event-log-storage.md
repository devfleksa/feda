# ADR-0004: SQLite with an append-only event and action log

- **Status:** Proposed
- **Date:** 2026-11-28

## Context

Volume is small: 24 leads per run (seed) and hundreds to low thousands of events and messages. We need event dedupe, a durable outbox for idempotent retries, per-lead memory, and replayable history for evals and the demo. The sandbox CRM (`/leads`, `/activities`) is the scored source of truth; our store is our own working memory and audit trail.

## Decision

Use one SQLite file (WAL mode, path from `GC_DB_PATH`). It has these tables:

- `events`: `event_id` PK and raw JSON. Insert-or-ignore is the dedupe.
- `actions`: outbox with idempotency key, request, response, status and attempts.
- `lead_memory`: derived facts per lead (budget, segment, goal, language, objections, consent, stage, last quote/hold/order).
- `llm_calls`: prompt version, input, output, latency and tokens.
- `eval_results`: agent version, scenario and per-assertion pass/fail.

## Alternatives considered

- Postgres: a server to run, and no benefit at this scale.
- In-memory only: we would lose dedupe and outbox state on restart, which breaks one-order safety.
- MCP server over the DB: adds latency and moving parts in the runtime path. Maybe later as a dev inspection tool.

## Consequences

- No ops, and the file can be copied for analysis.
- One writer process, so the orchestrator must own writes. That is fine for one agent process.
