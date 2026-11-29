# Architecture overview (living document)

Status: **implemented** (dev runs v0.5 and v0.6 scored 10/10 on `/dev/evaluate`). Decisions: ADR-0003 (one memory per lead, code orchestrator), ADR-0004 (SQLite), ADR-0006 (hybrid guard), ADR-0007 (Codex backend), ADR-0008 (sales engine). Update this file in the PR that changes the shape.

## Shape

**One serial worker and one memory per lead, a pure-code sales engine, an LLM only for reading and writing text, a hard policy guard in front of every API write.**

```
          ┌──────────── Sandbox API ────────────┐
          │ /events  /messages  /simulations    │
          │ /quotes /ticket-holds /orders /leads│
          └───▲─────────────┬───────────────────┘
              │ SandboxClient (auth, Retry-After, deterministic Idempotency-Keys)
┌─────────────┴─────────────▼───────────────────────────────────┐
│ Orchestrator (plain code, no LLM)                              │
│  poller: GET /events → dedupe(event_id) → lead inbox           │
│  scheduler: leads due on the run clock → Tick                  │
└─────────────┬───────────────────────────────────▲─────────────┘
              │ event / tick                      │ result signal
┌─────────────▼─────────── LeadWorker (one per lead, serial) ────┴─┐
│ extract (LLM) → Observation → engine.step → plan                 │
│   commands ─▶ guard ─▶ executor (outbox → API)                   │
│   moves    ─▶ compose (LLM) ─▶ guard (rewrite loop / template) ─▶ send │
└──────────────────────────────────────────────────────────────────┘
                      SQLite store: events, outbox, lead memory, transcript,
                      api/llm/guard logs, engine decisions, observations, eval results
```

## Components

| Component | Package | Responsibility | Not its job |
|---|---|---|---|
| **SandboxClient** | `gc_agent.api` | Typed async calls to every team endpoint. Bearer auth. Retries on 429/503/`IDEMPOTENCY_IN_PROGRESS` honouring `Retry-After`. Deterministic `idem_key()`. Pagination, ETag `-gzip` fix | Business decisions |
| **Store** | `gc_agent.store` | SQLite (WAL), every row scoped by `run_id` (ADR-0004). `events` (dedupe), `actions` outbox (written before the API call), `lead_memory`, `turns` (cross-channel transcript), `api_calls`, `llm_calls`, `guard_log`, `decisions` (engine trace), `observations` (one per customer message), `eval_results` | Talking to the API |
| **Orchestrator** | `gc_agent.orchestrator` | `loop.py`: poller, scheduler, openers warmest-first, crash replay, backpressure (`lead_slots`, `call_slots`, `llm_slots`). `worker.py`: one serial worker per lead, channel choice from consent, voice call loop, WhatsApp recap. `executor.py`: guard → outbox → API, confirm-timeout recovery via `GET /orders`. `knowledge.py`: live catalog + consent from `/runs/{id}/state`. `clock.py`: run clock. `context.py`: engine state → guard context. `ports.py`: `Extractor` / `Composer` interfaces | Writing text, choosing tickets |
| **Sales engine** | `gc_agent.engine` | Pure code, no I/O (ADR-0008). Needs profile → `recommend()` (eligible → available → affordable → choose → certain?) → derived phase → plan of *moves* for the composer and typed *commands* for the executor. Two-quote campaign check. Knobs in `tuning.py` | Text, I/O |
| **Brain** | `gc_agent.brain` | `llm.py`: OpenAI-compatible client with model fallback and JSON parsing; `codex.py`: local `codex` CLI backend (ADR-0007), chained to the API key as fallback. `extract.py`: customer text → `engine.Observation` (prompt `extract.v3`). `compose.py`: moves → text per channel and language (prompt `compose.v2`) | Deciding what to sell, final say on rules or prices |
| **Policy guard** | `gc_agent.policy` | Hybrid gate (ADR-0006). Code rules for consent, opt-out, commerce integrity, limits and prices; Jev for meaning (guarantees, travel claims, invented facts); lexical fallback that fails closed to safe templates (`templates.py`). Inbound: opt-out and manipulation only | Writing or rewriting text |

## Channels

There are no per-channel agents and no per-channel memory (ADR-0003). All three channels share the lead's state and transcript; only format and I/O differ, and that lives in `worker.py` / `executor.py`:

- **Voice** (`/simulations`): a channel whose "send" returns the customer's next turn. The worker keeps talking until the engine says stop, the call reaches 36 turns or 8.5 min (sandbox caps 40 / 10 min), then ends with a disposition, logs a call summary and recaps on WhatsApp.
- **WhatsApp** (`/messages`, `channel=whatsapp`): short messages.
- **E-mail** (`/messages`, `channel=email`): subject, `thread_id`, `in_reply_to` kept per lead so replies stay in one thread.

## Key flows

1. **Outreach:** skip opted-out and already-booked leads → check consent per channel from run state → pick a channel (voice if consented, otherwise WhatsApp) → open with a hook.
2. **Inbound reply:** event → dedupe → worker → guard reads it for opt-out/manipulation → extract → `engine.step` → CRM patch, commands, compose → guard → send. Stale replies (the customer already moved on) are skipped.
3. **Offer:** `recommend()` picks the tier from the stated role, goals and budget → probe quote without a code, then re-quote with the best server-eligible campaign → state the server price → on the extractor's explicit yes → hold → `/orders/confirm`. Student and Investor go through an eligibility request first. Sold out or stale quote: the recommendation moves and the engine re-quotes.
4. **Recovery:** confirm timeout → retry with the same key → verify with `GET /orders?lead_id=` → never a double order. Restart → unprocessed events are replayed from the store.

## Open questions

- Hidden runs: does the run carry `scenario_id`, and does persona selection change anything we do (`--scenario-personas` is dev only)?
- Polling vs. webhooks: polling is what we run (no public host needed).
