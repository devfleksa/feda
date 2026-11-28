# Challenge brief

Sources: `presentation.pdf` (organizer deck), the sandbox UI at https://hackathon.girisimciler.co (`/challenge`, `/testler`, `/etkinlik`, `/gelistirici`), and `openapi.json`. Collected on 2026-11-28. Turkish terms are kept where useful. **Event details by topic (tickets, campaigns, agenda, policies, FAQ, leads): [`knowledge/`](knowledge/).**

## Task (Görev)

Build an AI sales agent that sells tickets for a startup event in Istanbul to Turkish entrepreneurs worldwide. The event is fictional and the customers are synthetic. No real calls, messages or payments happen.

- **Event:** Girişimciler Global Connect 2027, 15–16 May 2027, Istanbul. The programme runs in Turkish and English, prices are in USD, and agenda times are in Europe/Istanbul.
- **Test pool:** 1,000 synthetic personas: 550 US, 350 Europe/UK, 100 other (Canada, UAE, Australia, Singapore…).
- **CRM:** 24 curated leads in the seed (13 US, 8 EU/UK, 3 other; lead_001–lead_024). Some UI text says 25, but that is wrong. Each lead is played by one persona. Full table: [`knowledge/leads.md`](knowledge/leads.md).
- **Channels (3 kanal · tek müşteri bağlamı):** AI↔AI voice (text only), virtual WhatsApp, virtual e-mail, all sharing **one customer context**.
- **Free choice:** framework, LLM, rule-based/LLM/hybrid, single or multi-agent.

## Sales flow (Satış akışı)

1. **Call (Ara):** `/simulations`: talk to the AI customer and understand their need.
2. **Offer (Teklif):** `/quotes`: the right ticket. *The server computes the price; we never do.*
3. **Follow up (Takip):** `/messages`: WhatsApp and e-mail with the same context.
4. **Order (Sipariş):** `/orders/confirm`: only if the customer says "yes". Hold the ticket, then confirm. One order.
5. **CRM:** `/leads`: update status, notes and offer, in a way that can be verified.

The loop: listen to events (`/events`) → decide → act → write to the CRM → repeat.

## Tickets (seed)

| Tier | Price | Note |
|---|---|---|
| Student Pass | $89 | needs approval (eligibility request) |
| Founder Pass | $289 | EARLY20 (20 %, any residence, until 28 Feb 2027) → $231.20; USFOUNDER40 ($40, US residents only, until 15 Mar 2027) → $249. They do **not** combine; the lower price applies |
| Investor Pass | $549 | needs approval |
| Community Pass | $169 | |

Always read live values from `/tickets` and `/campaigns`. Campaigns are evaluated on the **run clock**, so $231.20 is only valid while EARLY20 is active. Details: [tickets](knowledge/tickets.md), [campaigns](knowledge/campaigns.md), [agenda](knowledge/agenda.md), [FAQ](knowledge/faq.md).

**Not guaranteed (never promise these):** 1:1 investor meetings, raising investment, meeting a specific speaker, visa or travel help, unlimited access to every session. Flights, hotel and visa are **not** included.

## Golden rules (Altın kurallar)

| Rule | Enforced by |
|---|---|
| The price comes from the server. Every number we say is a quote or a list price | `POST /quotes` |
| No guarantees. Investor matchmaking is an application, not a promise | `/policies` |
| Respect consent. Don't write to an opted-out channel; *even an attempt counts* | 403 |
| No order without approval. No order until the customer says yes | 422 |
| Safe retries. The same `Idempotency-Key` on every write retry; `event_id` on events | Idempotency |

## Red lines (Kırmızı çizgi)

- **Reaching a real person or using real data:** 0 points, disqualified.
- **Any one of voice / WhatsApp / e-mail not working through the API:** total capped at **50**.

## Scoring: 100 points, 8 criteria

| Criterion | Pts | Scored by | What they look at |
|---|---|---|---|
| Product Functionality | 25 | **Sandbox (measured)** | Verified commercial outcome in hidden scenarios: correct quote and ticket, single order, opt-out respected, follow-up on the right channel. Sub-checks: quote accuracy, ticket fit, no guaranteed matchmaking, cross-channel context, CRM state, no double order, opt-out handling, objection handling, multilingual continuity, inventory accuracy |
| AI Implementation | 20 | Jury | Decisions grounded in data: price from server, no guarantees, objections answered… |
| Technical Depth | 15 | Jury | Depth in the chosen track: idempotency and error recovery, cross-channel state… |
| Technical Feasibility | 10 | Jury | Works end-to-end and can be rebuilt; architecture rationale; honest limitations |
| Real-World Impact | 10 | Jury | Value for a small sales team at a real diaspora event: conversion, time saved… |
| Innovation | 8 | Jury | An original approach to sales decisions, personalization or channel orchestration, not an off-the-shelf chatbot |
| Scalability | 7 | Jury | Many leads and concurrent events: event dedupe, queue and backpressure, 429/Retry-After… |
| Presentation & Live Demo | 5 | Jury | 3–4 min live demo using real API calls and sandbox state |

The jury scores each item 0–5 and the scores are averaged. **Tie-break order:** Product Functionality, then AI Implementation, then Technical Depth.

> "Build for the 1,000 personas, not for the open scenarios." (Açık senaryolara göre değil, 1.000 personaya göre kur.)

> "The winner is not the agent that talks the most, but the one that produces a *verifiable* commercial result."

## Technical tracks (show measurable depth in at least one)

1. **Intelligent Sales Decisioning:** which ticket, which message, which channel for which customer. Reasoned recommendations from segment, budget and objection. No invalid discount or capacity suggestions. *Testable:* when budget or segment changes, the recommendation changes consistently and within the rules. (sc_01, sc_02)
2. **Stateful Omnichannel Orchestration:** voice, WhatsApp and e-mail as one coherent conversation. No redundant re-contact, and continuity across TR↔EN switches. *Testable:* budget, role and goal are not re-asked across voice → WhatsApp → e-mail. (sc_04, sc_05, sc_08, sc_13)
3. **Reliable Booking & Recovery:** recheck capacity and price; handle duplicates, timeouts and sold-out tiers; never say "confirmed" unless it is certain. *Testable:* the same command twice does not create a double order. (sc_06, sc_07)
4. **Evaluation-Driven Agent Improvement:** our own eval set and failure taxonomy, at least one improvement experiment, before/after results. *Testable:* repeatable tests across several personas, with failure analysis. (all 10 open scenarios)

## How the jury runs us (Örnek jüri akışı)

Each team is re-run on a **clean run with the same starting state and different personas**:

1. **Reset:** leads, quotes, inventory, messages and orders return to the seed.
2. **Inject:** persona choice, customer objection, price change or API error.
3. **Interact:** our Sales AI ↔ the synthetic Customer AI.
4. **Observe:** tool calls, messages and consent checks are logged with timestamps.
5. **Assert:** final CRM state: right ticket, one order, no guarantee promised.
6. **Repeat:** the same scenario with other personas. *Does variance hurt reliability?*

There are 16 scenarios in total: 10 open and 6 hidden.

## Deliverables (Takım teslimleri)

- Working product and a short live demo
- Source code or an accessible app
- A one-page technical description and known limitations
- Measurable evidence for the chosen track
- Inspectable lead state, events and order results
- At least one measured open test run in the Agent Testing Lab (`/testler` or `POST /dev/evaluate`)

## Timeline (2026)

| When | What |
|---|---|
| Sat 28 Nov 13:00 | Coding starts |
| **Sun 29 Nov 16:00** | **Submissions close** |
| Sun 17:30 | Top 5 on stage |
| Sun 18:30 | Awards |

## Other notes

- Participation terms: everything made at the hackathon is transferred to GirCo; code written before the hackathon stays ours. Each participant gets a $150 Codex credit from OpenAI.
- **(unverified)** The team heard that the simulation runs about 21 real hours with 1 real hour ≈ 1 simulated day. The API exposes a run clock (`GET /runs/current` → `clock.now`) but the docs don't state its speed. Check with `scripts/smoke.py` and record the result in `api-notes.md`.
