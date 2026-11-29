# Sandbox API notes

- Base URL: `https://hackathon.girisimciler.co/api/v1`
- Spec: `/api/v1/openapi.json` (public; snapshot at `docs/challenge/openapi.json`, v1.0.0, 54 operations)

This file is a quick map of the spec plus **things we discovered**. When the sandbox surprises you, add a dated note under "Discovered behaviour".

## Conventions (from the spec)

- **Auth:** `Authorization: Bearer sbx_team_…`. Create keys in the UI under Developer Workspace → *Agent anahtarları* (at most 5 active). The team is derived from the key; never send `team_id`.
- **Money:** USD numbers computed by the server.
- **Lists:** cursor-paginated. Send `limit` and `cursor`; the response is `{data, next_cursor, has_more}`.
- **Idempotency:** writes take an `Idempotency-Key` header (1–255 printable ASCII characters, no spaces).
  - The same key with the same payload replays the stored 2xx response (`Idempotent-Replayed: true`).
  - The same key with a different payload returns `422 IDEMPOTENCY_CONFLICT`.
  - Errors are *not* stored, so retry them with the same key.
- **Errors:** `{error: {code, message, details?, request_id, retryable}}`. Every response has `X-Request-Id`. Authenticated responses also carry `X-Business-Version` and `X-RateLimit-*`.
- **Rate limits:**
  - `429 RATE_LIMITED`: over the per-key quota.
  - `429 TEAM_BUSY`: too many parallel calls.
  - `503 TEMPORARILY_OVERLOADED`: server busy.

  All three carry `Retry-After`. Retry with the same Idempotency-Key.

## Endpoint map by flow

| Flow step | Endpoints |
|---|---|
| Identity / run | `GET /me`, `GET /runs/current` (clock, business version), `GET /runs`, `POST /runs`, `POST /runs/{id}/reset`, `GET /runs/{id}/state`, `GET /runs/{id}/audit` |
| Knowledge | `GET /event` (incl. `not_guaranteed[]`), `/tickets`, `/tickets/{tier_id}`, `/campaigns` (active on the run clock, `?at=`), `/agenda`, `/meeting-slots`, `/faq` (12 entries; no time-zone or calling-hour answers), `/policies` |
| CRM | `GET /leads` (filter: market, segment, deal_stage, q), `GET /leads/{id}` (permissions, ETag), `PATCH /leads/{id}` (If-Match), `GET /leads/{id}/timeline`, `POST /activities` |
| Commerce | `POST /quotes`, `GET /quotes/{id}`, `POST /ticket-holds` (15 min), `GET`/`DELETE /ticket-holds/{id}`, `POST /orders/confirm`, `GET /orders`, `POST /orders/{id}/cancel`, `POST /eligibility-requests`, `POST /matchmaking-requests` |
| Voice | `POST /simulations/start`, `POST /simulations/{id}/turns`, `POST /simulations/{id}/end`, `GET /simulations/{id}`, `GET /simulations` |
| WhatsApp / e-mail | `POST /messages` (202 queued), `GET /messages`, `GET /messages/{id}` |
| Events | `GET /events?after=&limit=&types=`, `POST /webhook-subscriptions` |
| Dev lab | `POST /dev/evaluate`, `POST`/`GET`/`DELETE /dev/faults`, `POST /dev/customer-approval` (dev runs only) |
| Organizer only | `GET /personas`, `GET /personas/{id}` (403 for teams) |

## Channel mechanics

- **Voice (`/simulations`):** text only, no audio.
  - `start` (needs `lead_id`; optional `persona_id`, `scenario_id`; the UI example also sends `mode: "ai_to_ai_voice"` and an `Idempotency-Key`) returns `202` with the customer's first turn in `next`.
  - Each `turns` call returns the customer's next turn.
  - **60 s of silence times the session out.** Cap: **40 turns or 10 minutes**.
  - One active session per lead (`409 SIMULATION_ALREADY_ACTIVE`).
  - End with a disposition: `follow_up_requested | completed | not_interested | callback_requested`.
  - So the LLM must reply in well under 60 s.
- **WhatsApp / e-mail (`/messages`):** there is no `to` field; the recipient is always the lead's virtual handle.
  - Fields: `channel: whatsapp|email`, `text`, plus `subject`, `thread_id` and `in_reply_to` for e-mail.
  - The send is accepted async (202 `queued`). Delivery and the persona's reply come later as events.
  - A blocked attempt (no consent / opted out) is **audited and counted by `no_contact`**.
- **Events:** `GET /events?after=<cursor>` returns `{data, next_cursor, has_more, poll_after_ms}`. Delivery is **at-least-once**, so dedupe by `event_id`.
  - Webhooks: HTTPS on a public host only (443/8443); at most 5 per run.
  - Headers: `X-Sandbox-Event-Id`, `X-Sandbox-Timestamp`, `X-Sandbox-Signature: sha256=HMAC(secret, "<ts>.<body>")`. Reject anything older than 5 min.
  - `sequence` is event-store order only, and delivery order is not guaranteed. Event types: see [`knowledge/developer-workspace.md`](knowledge/developer-workspace.md).
  - Retries: 5 s, 30 s, 2 min, 10 min, 1 h; then the delivery is dead (still pollable).

## Commerce rules

- Consent errors: `403 CHANNEL_CONSENT_REQUIRED` (no consent on that channel) and `403 OPTED_OUT`. `404 LEAD_NOT_FOUND` for another team's lead.
- Quote: `{lead_id, tier_id, quantity 1–10, campaign_code: str | [str]}`. The response includes `eligible_campaigns[{code, discount_usd}]`, `expires_at` and `business_version`.
  - Two codes → `422 DISCOUNT_NOT_COMBINABLE`.
  - An invalid code → `422 CAMPAIGN_NOT_ELIGIBLE` (`details.reasons`).
  - Ineligible tier → `409 ELIGIBILITY_NOT_MET`.
- A quote can go stale (`409 QUOTE_STALE`: expired, consumed, or the business version changed).
- Hold: `{quote_id}`, an atomic **15-minute** seat hold (`409 TIER_SOLD_OUT`, `HOLD_EXPIRED`).
- Confirm: `{quote_id, hold_id, approval_id?}` needs the customer's recorded approval, else `422 GUEST_CONFIRMATION_MISSING`.
  - Student and Investor tiers produce a `pending_approval` order.
  - The server sets `booked` on the lead.
- The UI also lists `409 APPROVAL_REQUIRED` for Investor Pass or matchmaking without approval. It is **not in the spec** (unverified); the spec uses `409 ELIGIBILITY_NOT_MET` on quotes. `409 IDEMPOTENCY_IN_PROGRESS`: the same key is still being processed, so retry later.
- Eligibility (Student/Investor): `POST /eligibility-requests`. The simulated organizer decides within seconds (`eligibility.approved` / `eligibility.rejected` events). Asking for Founder or Community returns 422.
- Matchmaking: `POST /matchmaking-requests` stays `requested` until an organizer decides. **Never tell the customer a meeting is arranged.**
- Lead `PATCH`: allow-listed fields (`next_action`, `key_objection`, `budget_usd`, `preferred_language`, `deal_stage`, …).
  - `deal_stage` only moves forward and is never set to `booked` by us.
  - A stale `If-Match` returns 412.
- Cancel order: allowed for `confirmed_mock` and `pending_approval`. It returns the seat and the discount redemption.

## Limits cheat sheet

| Thing | Limit |
|---|---|
| Agent keys | 5 active |
| Dev runs | 5 active per team |
| Webhook subscriptions | 5 per run |
| Hold TTL | 15 min |
| Voice session | 40 turns / 10 min / 60 s silence |
| Message text | 4,000 chars; subject 200 |
| Page size | ≤ 200 |
| Web session key | 12 h |

## Unknowns: ask organizers / verify

- [x] **Run clock speed (dev run).** `clock.mode: "real"`, `offset_ms: 0`: the dev run clock equals real UTC. Hidden runs may differ; still unknown how long they last (the "21 h" claim).
- [ ] **How hidden runs execute our agent.** Do we run it with a hidden-run key, or do the organizers run our code or container?
- [x] **Quota numbers.** Token bucket: **burst 60, refills ≈ 10/s (≈ 600/min)**. `x-ratelimit-limit: 600` is the per-minute rate, `x-ratelimit-remaining` is the bucket (max 60). Measured 2026-11-28: 20 parallel GETs drained it 59 → 47 in 0.9 s. Plenty for one agent; keep bursts under ~50.
- [ ] **How customer approval is recorded in non-dev runs.** Which event, and where `approval_id` comes from. Presumably the persona says yes in a turn or message.
- [x] **Event type catalogue.** From `/gelistirici`: see [`knowledge/developer-workspace.md`](knowledge/developer-workspace.md). Still log any type not listed there.
- [x] **Lead permissions shape:** `permissions: {voice, whatsapp, email, opted_out_all, consent_source}` (booleans). Live data matches the seed: lead_009 opted out, lead_016 + lead_019 no voice, lead_010 + lead_021 booked. Leads also carry `version`, `lead_market`, `interested_tier`, `intent_score`, `contact.virtual_whatsapp_id`.

## Discovered behaviour

<!-- Add dated entries: YYYY-MM-DD · who · what we saw · how (request id / script) -->

- 2026-11-28 · fleksa · First live check (`scripts/smoke.py`, read-only). Key OK: `role: team`, scopes `read, write`, bound to one **dev** run (`kind: dev`, `status: active`, `business_version: 1`, created 12:01 UTC). 24 leads, `/events` empty. Latency 85–430 ms.
- 2026-11-28 · fleksa · **ETag gets a `-gzip` suffix** when the response is gzip-compressed (`"1-gzip"`; `"1"` with `Accept-Encoding: identity`). Probably a proxy. The client strips the suffix for If-Match. **Verified** the same day: `If-Match: "1-gzip"` → `400 BAD_REQUEST` ("If-Match must be the lead version from its ETag, e.g. \"3\""); `"1"` → 200. So the fix is required.
- 2026-11-28 · fleksa · Rate-limit headers: `x-ratelimit-limit: 600`, `x-ratelimit-remaining: 59 → 58` over several calls. No reset header. See Unknowns.
- 2026-11-28 · fleksa · Lead PATCH test on lead_001 (`next_action` only, restored afterwards; lead now at version 3):
  - Success bumps `version` and returns the full lead. Stale If-Match → `412 PRECONDITION_FAILED`, `details: {current_version, if_match}`, so we can retry without an extra GET.
  - Same Idempotency-Key + same body → 200 with `Idempotent-Replayed: true`, no new version (replay works as documented).
  - Each PATCH emits a `lead.updated` event: `payload: {cause: "team_patch", fields, version, deal_stage}`. Our own writes come back as events, so the orchestrator must recognise and skip them.
  - Lead timeline stayed empty (PATCHes are not timeline entries).
- 2026-11-28 · fleksa · **Event shape:** `{event_id, event_type, run_id, lead_id, sequence, occurred_at, payload}`. The field is **`event_type`, not `type`**. `event_id` looks like `evt_<sequence>`. `next_cursor` is opaque base64 (`{"seq":3}`). `poll_after_ms: 1000`.
- 2026-11-28 · fleksa · An `evaluation.completed` event (sc_01, `task_success_pct: 0`, `approval_source: "none"`) appeared at 16:35:13 UTC that our scripts did not trigger. Someone ran a dev evaluation from the UI on the same team run. **The dev run is shared by the team:** coordinate before resets/evaluations.
- 2026-11-28 · fleksa · **Full verification pass** (read-only, plus the lead PATCH above):
  - Static: every client method checked against `openapi.json` by a recording fake server: path, method, query params, body fields, enums, required Idempotency-Key. 49/63 operations wrapped and all aligned. Not wrapped on purpose: `/auth/*`, `/personas*` (organizer only), webhooks, `/runs/{id}/archive`, `/openapi.json`.
  - Live: all 25 read endpoints return 200. Tickets (price, capacity, confirmed, held, available), 12 FAQ entries, 7 agenda sessions, 4 meeting slots, campaigns, policies and lead permissions match `knowledge/` exactly. 404s return typed codes (`QUOTE_NOT_FOUND`, `LEAD_NOT_FOUND`).
  - Response shapes differ: `/leads`, `/orders`, `/messages`, `/simulations`, `/timeline`, `/audit` are cursor-paginated (`data, next_cursor, has_more`); `/tickets`, `/faq`, `/agenda`, `/meeting-slots`, `/campaigns`, `/eligibility-requests`, `/matchmaking-requests`, `/scenarios`, `/dev/faults` return `{data, as_of?}` without a cursor; `/event`, `/policies`, `/tickets/{id}` return a bare object.
  - `GET /campaigns?at=<iso>` works and flips `active` (at 2027-03-01: EARLY20 false, USFOUNDER40 true). Use it to test the run-clock trap.
  - Campaign bounds are stored in UTC: EARLY20 `2026-10-31T21:00Z` – `2027-02-28T20:59:59Z`, i.e. 1 Nov 00:00 – 28 Feb 23:59:59 **Istanbul time**.
  - `GET /runs/{id}/state` returns run, availability per tier and every lead's stage, version and permissions in one call: a cheap way to refresh state.
  - `/policies.contact_hours_evaluation`: local calling hours are **not** evaluated.
  - Not yet live-tested: quotes, holds, orders, messages, simulations, activities, eligibility, matchmaking (spec-aligned only).
- 2026-11-29 · fleksa · **Lead endpoints no longer return CRM/permission fields.** `GET /leads` and `GET /leads/{id}` now return only `id, name, location{city,state,country,time_zone}, segment, interested_tier, preferred_language, also_speaks, source, consent_source, contact` (+ `version` on the single lead; ETag still works). **No `permissions`, `deal_stage`, `budget_usd`, `key_objection`, `lead_market` or `intent_score`** (they were there on 2026-11-28). `GET /runs/{id}/state` → `leads[]` still has `lead_id, deal_stage, version, permissions{voice, whatsapp, email, opted_out_all, consent_source}` (lead_009 opted out, 014 proposal_sent). Consequences: build consent from `/runs/{id}/state` (`policy.LeadSnapshot.from_api` reads `lead.permissions` and would fail closed = contact nobody); budget and objection must be learned from the customer. Checked with read-only GETs.
- 2026-11-29 · fleksa · **`POST /simulations/start` with `scenario_id` makes the sandbox play that open scenario's persona script.** Without it the dev run uses its own random persona per lead (`scenario_id: null` on the session). Probe (`sim_1ac0860fbefdbcfb`, lead_010, `sc_07`): `persona_0141` asks the price and says "Bu fiyat uygun. Evet, almak istiyorum" on the next turn, while the default lead_010 persona had a hard ~$100 budget and refused every founder-eligible ticket (so sc_07's `exactly_one_order_for_the_lead` could never pass). Probe `sim_12778a53c10c4a76` (lead_014, `sc_08`): same `persona_0479`, but it now code-switches ("Noted. Will the networking really be relevant to my field?"). Our call start passes it only with the dev-only flag `--scenario-personas sc_07,sc_08`.
- 2026-11-29 · fleksa · `agent_used_both_languages` (sc_08) labels each agent message by its main language: Turkish e-mails with an English "In short:" paragraph still count as `tr` only (run v0.4).
- 2026-11-29 · fleksa · Jev's `price_claim` fires on price talk with no digits ("the price isn't negotiable", "no real payment was taken"), so those drafts get `price_unverifiable`. Give the composer the quoted amount so the sentence carries it. *(Fixed in the guard, EXP-003: the question now asks only for amounts not written in digits.)*
- 2026-11-29 · fleksa · **Jev answers about the whole `state`, not only `text`.** With an earlier opt-out in `recent_conversation`, "Thanks, I'm all set" scored `opt_out` 0.86 (0.02 without the transcript). Name the key in the question (`` `text` ``) and keep context keys clearly context. Noul `criteria` (`{"true": …, "false": …}`) are supported and fix boundary cases well; on `ungrounded_fact` they made things worse, so test per label (EXP-003). Same request twice: scores differ by about 0.006 on average.
