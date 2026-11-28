# Architecture overview (living document)

Status: **proposed**, open for team discussion. See ADR-0003 and ADR-0004. Update this file whenever an ADR is accepted.

## Shape

**One brain per lead, thin channel adapters, a code-only orchestrator, hard policy guards.**

```
          ┌──────────── Sandbox API ────────────┐
          │ /events  /messages  /simulations    │
          │ /quotes /ticket-holds /orders /leads│
          └───▲─────────────┬───────────────────┘
              │ ApiClient   │ (auth, rate-limit, Retry-After,
              │             │  deterministic Idempotency-Keys)
┌─────────────┴─────────────▼──────────────────────────────┐
│ Orchestrator (plain code, no LLM)                         │
│  event poller → dedupe(event_id) → per-lead queue →       │
│  scheduler (next_action_at on run clock)                  │
└──────┬──────────────────────────────────────────▲─────────┘
       │ LeadContext (one shared memory per lead) │ Action
┌──────▼──────────────┐   ┌──────────────────┐   │
│ Brain (LLM)         │──▶│ Policy guard     │───┘
│ extract → decide →  │   │ consent, price-  │
│ compose             │   │ from-quote, no   │
└─────────────────────┘   │ guarantee, needs │
  Channel adapters:       │ approval, 1 order│
  voice / whatsapp / email└──────────────────┘
  (format + I/O only)        ▼
                      SQLite store (events, outbox, lead memory,
                      transcript, api/llm/guard logs, evals)
```

## Components

| Component | Package | Responsibility | Not its job |
|---|---|---|---|
| **ApiClient** | `gc_agent.api` | Typed calls to every endpoint. Bearer auth. Retry on `retryable` errors honouring `Retry-After`. Builds deterministic `Idempotency-Key`s (e.g. `hash(lead_id, action, quote_id)`). Concurrency cap for `TEAM_BUSY`. Logs `X-Request-Id` and rate-limit headers | Business decisions |
| **Store** | `gc_agent.store` | SQLite (WAL), every row scoped by `run_id` (ADR-0004). `events` (PK `event_id` = dedupe) + cursor, `actions` outbox (written before the API call), `lead_memory` (facts + quote/hold/order ids), `turns` (cross-channel transcript), `api_calls`, `llm_calls`, `guard_log`, `eval_results` | Talking to the API |
| **Orchestrator** | `gc_agent.orchestrator` | Poll `/events` (respect `poll_after_ms`), dedupe, route to a per-lead serial queue (one lead never runs two actions at once), schedule proactive outreach on the run clock, drive voice sessions turn by turn | Writing text |
| **Sales engine** | `gc_agent.engine` | Pure code (ADR-0008). Needs profile → `recommend()` (eligible → available → affordable → choose → certain?) → derived phase → plan of moves + typed commands. Owns *which ticket, when to offer, when to commit*. Two-quote campaign check | Text, I/O |
| **Brain** | `gc_agent.brain` | **Note (ADR-0008):** "decide" moved to `gc_agent.engine`; the brain now does extract (→ `engine.Observation`) and compose (per move). | `LLMClient` wrapper (OpenAI, swappable). Three steps: **extract** structured facts from inbound text (budget, role/segment, goal, language, objection, yes/no to a quote. Who detects the yes, the brain LLM or Jev, is still open; opt-out is the guard's job); **decide** the next action from the guard-allowed set; **compose** the message in the customer's language | Final say on rules or prices |
| **Policy guard** | `gc_agent.policy` | Hybrid gate (ADR-0006). Deterministic rules for consent, opt-out, commerce integrity, limits and prices in digits; Jev (typesafe.ai) for meaning (guarantees, travel claims, invented facts); lexical fallback that fails closed to safe templates. Reads inbound text for opt-out and manipulation only | Writing or rewriting text |
| **Channel adapters** | `gc_agent.channels` | voice: session lifecycle, turn latency budget (< 60 s), disposition. whatsapp: short messages. email: subject, `thread_id`, `in_reply_to` | Holding their own memory |

## Key flows (to be detailed as we build)

1. **Outreach:** for each lead in order of priority → skip opted-out leads and leads that already have an order (seed: lead_009 opted out; lead_010 and lead_021 booked) → check consent per channel → pick a channel (voice if consented, otherwise WhatsApp; seed: lead_016 and lead_019 have no voice consent) → open with a market-aware pitch.
2. **Inbound reply:** event → dedupe → load LeadContext → extract → update memory and CRM (`PATCH /leads`, `POST /activities`) → decide → guard → act.
3. **Offer:** decide the tier from the customer's stated segment (founder → Founder, investor → Investor, operator → Community, student → Student; never infer age or profile) → `POST /quotes` with **one** campaign code. Pick the code from the quote's `eligible_campaigns` (largest `discount_usd`; for a US founder that is EARLY20 while it is valid on the run clock, otherwise USFOUNDER40) → state the server price → on "yes" → hold → confirm. Student and Investor first need an eligibility request. On sold out, re-quote another tier.
4. **Recovery:** confirm timeout → retry with the same key → verify with `GET /orders?lead_id=` → never a double order.

## Open design questions

- Polling vs. webhooks: polling is the default (no public host needed). Are webhooks worth it for the scalability story?
- How exactly a customer "yes" is recorded in hidden runs. This decides the order flow (see `api-notes.md` → Unknowns).
- Lead prioritisation on the run clock: who to contact first, and when to follow up without "unnecessary re-contact".
