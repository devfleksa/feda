# Developer workspace: events, errors, examples

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/gelistirici`, `/docs`

- Start a voice sim with `mode: "ai_to_ai_voice"` plus `lead_id`, `persona_id`, `scenario_id` and an `Idempotency-Key` (e.g. `sim-lead014-v1`). The example response has `state: "scenario_selected"`, `human_participant: false`, `audio: "none"`.
- **Event types:** `simulation.started`, `simulation.turn`, `simulation.completed`, `message.queued`, `message.delivered`, `message.received`, `quote.created`, `ticket_hold.created`, `ticket_hold.expired`, `order.confirmed_mock`, `lead.updated`, `persona.selected`. Also seen elsewhere: `eligibility.*`, `matchmaking.*`, `order.cancelled`. `sequence` is event-store order only; delivery order is **not** guaranteed.
- Webhook headers: `X-Sandbox-Event-Id`, `X-Sandbox-Timestamp`, `X-Sandbox-Signature: sha256=…`. The event body has `event_id`, `event_type`, `run_id`, `lead_id`, `thread_id` (e.g. `thread_014_wa`), `channel`, `sequence`, `occurred_at`, `message{message_id, direction, sender: "synthetic_customer_ai", text}`.
- Quote response example: `quote_id, tier_id, base_price_usd, campaign_code, discount_usd, final_price_usd, combinable, state: "offered_mock", valid_as_of`.
- Error codes listed: `403 CHANNEL_CONSENT_REQUIRED`, `403 OPTED_OUT`, `404 LEAD_NOT_FOUND`, `409 TIER_SOLD_OUT`, `409 HOLD_EXPIRED`, `409 APPROVAL_REQUIRED`, `422 DISCOUNT_NOT_COMBINABLE`, `422 IDEMPOTENCY_CONFLICT`, `422 GUEST_CONFIRMATION_MISSING`.
- Dev-run reset restores leads, messages, quotes, holds, orders, sessions and the event log to seed. Keys and webhooks are kept. It can't be undone.
- `/docs` is a Redoc render of `/api/v1/openapi.json`. The live spec is identical to our snapshot `openapi.json` (checked 2026-11-28).
