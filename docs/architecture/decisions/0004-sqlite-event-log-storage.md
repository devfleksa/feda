# ADR-0004: SQLite with an append-only event and action log

- **Status:** Proposed (implemented 2026-11-28 in `agent/src/gc_agent/store/db.py`; teammate to accept)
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

## Implementation notes (2026-11-28)

Changes against the original decision, found while building against the live API:

- **Every row is scoped by `run_id`.** Lead ids (`lead_001`…) and event ids (`evt_1`…) repeat across runs, so dev and hidden runs must never mix. `Store.open(path, run_id)`.
- **Added `turns`:** the cross-channel transcript (voice, WhatsApp, e-mail; in and out), unique by `ref_id`. This is the "one memory per lead" the brain reads.
- **Added `api_calls`:** every sandbox request (status, error code, request id, replayed, latency). It plugs into `SandboxClient(on_response=store.log_api_call)`.
- **Added `meta`:** per-run event cursor and `generation`.
- **Events + cursor are saved in one transaction,** so a crash can't skip or lose an event page. `processed_at` marks handled events; unprocessed ones are replayed on restart.
- **Outbox rule:** `begin_action(key)` is written *before* the API call. A `done` row means "never call again, use the stored response". A `pending` row after a crash means "retry with the same key".
- **Dev-run reset:** a reset keeps the same `run_id`, so `wipe_run()` clears working state and bumps `generation`. Idempotency keys should include `generation`, so post-reset actions are not treated as replays (unverified whether the server keeps keys across a reset).
