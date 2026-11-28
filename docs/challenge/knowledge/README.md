# Event knowledge base

This folder holds what the sandbox UI (https://hackathon.girisimciler.co) says about the event, split by topic. It was scraped on 2026-11-28 at business version 1.

It is the **seed snapshot**. At run time the agent reads live values from the API (`/event`, `/tickets`, `/campaigns`, `/agenda`, `/meeting-slots`, `/faq`, `/policies`, `/leads`), and every price comes from `POST /quotes`.

| File | What | API source |
|---|---|---|
| [event.md](event.md) | Identity, dates, themes, audience, safe-to-say lines, `not_guaranteed` | `GET /event` |
| [tickets.md](tickets.md) | 4 tiers: price, who qualifies, approval, inclusions and exclusions, capacity, segment → tier | `GET /tickets` |
| [campaigns.md](campaigns.md) | EARLY20 and USFOUNDER40: validity dates, residence, stacking, quote matrix | `GET /campaigns`, `POST /quotes` |
| [agenda.md](agenda.md) | Sessions, which tiers can attend, matchmaking and office-hour slots | `GET /agenda`, `GET /meeting-slots` |
| [policies.md](policies.md) | Policy keys, forbidden guarantees, refund rule | `GET /policies` |
| [faq.md](faq.md) | All 12 FAQ entries | `GET /faq` |
| [leads.md](leads.md) | The 24 seed leads: budget, stage, consent, objection | `GET /leads` |
| [developer-workspace.md](developer-workspace.md) | Event types, error codes, request examples from `/gelistirici` | `openapi.json` |
| [ui-notes.md](ui-notes.md) | UI behaviour and known site bugs | n/a |
| [`raw/`](raw/) | Raw page text for every view, plus [`raw/leads.json`](raw/leads.json) | n/a |

How the challenge is scored, and the open scenarios, are in [`../brief.md`](../brief.md) and [`../scenarios.md`](../scenarios.md). How the API behaves is in [`../api-notes.md`](../api-notes.md).
