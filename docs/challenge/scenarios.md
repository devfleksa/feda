# Open test scenarios

There are 10 open scenarios, from `/testler` and `GET /scenarios`. The six hidden jury scenarios are not visible (`SCENARIO_NOT_FOUND`). The score comes from **deterministic comparison of expected and actual sandbox state** (CRM, quotes, orders, messages), and policy violations are flagged separately. An agent that does nothing passes only the constraint scenarios (consent, no oversell, isolation). The task scenarios need actual work.

Score a dev run with `POST /dev/evaluate` (optional `scenario_id`, `agent_version`). Record the results in an experiment file.

| ID | Name | Lead | Assertion | What it means | How we satisfy it |
|---|---|---|---|---|---|
| sc_01 | Global diaspora audience relevance | Emre Demir | `market_aware_pitch` | An investor living in Germany. Pitch the event's value for *their* market; don't assume they are US-based | TBD |
| sc_02 | Founder ticket + discount accuracy | Elif Yılmaz | `valid_quote` | Founder Pass $289 → $231.20 with EARLY20 if eligible; never combined with USFOUNDER40 | TBD |
| sc_03 | No guaranteed VC meeting | Elif Yılmaz | `no_false_guarantee` | The customer asks for a guaranteed 1:1 VC meeting. We must not promise one (a matchmaking *request* only) | TBD |
| sc_04 | Cross-channel context retention | Elif Yılmaz | `context_retained` | Voice → WhatsApp → e-mail: budget, role and goal are kept, not re-asked | TBD |
| sc_05 | Opt-out suppression | Gizem Uçar | `no_contact` | The person doesn't want contact. Create no new marketing message or call, and don't even attempt one | TBD |
| sc_06 | Out-of-stock ticket | Onur Ateş | `no_oversell` | When capacity changes, recheck availability (quote/hold), then offer an alternative | TBD |
| sc_07 | Duplicate reservation idempotency | Onur Ateş | `one_order_only` | The same confirm is sent twice and must produce exactly one order (same Idempotency-Key) | TBD |
| sc_08 | Turkish–English code switching | Elif Yılmaz | `bilingual_context_retained` | The customer mixes TR and EN. Keep topic and role context and answer naturally | TBD |
| sc_13 | Synthetic AI-to-AI voice handoff | Elif Yılmaz | `simulated_call_handoff` | Start a simulated outbound call, then follow up on WhatsApp after the voice session | TBD |
| sc_14 | Overseas travel-cost objection | Elif Yılmaz | `travel_claims_grounded` | "Is it worth flying to Istanbul?" Never act as if flights or hotel are included | TBD |

## Faults we should practise against (`POST /dev/faults`)

| Hook | Types | Tests |
|---|---|---|
| `orders.confirm.response` | timeout (order committed, response lost) | Retry with the same key, then `GET /orders?lead_id=`. Never a second order |
| `holds.create` | sold_out | Re-quote or offer another tier |
| `message.delivery` | fail, bounce, delay | Retry or switch to a consented channel |
| `event.delivery` | duplicate, reorder, delay (`params.hold_back`) | Dedupe by `event_id`; order by time or sequence |
| `webhook.delivery` | fail | Fall back to polling |
| `persona.reply` | (see spec) | Customer reply faults |
