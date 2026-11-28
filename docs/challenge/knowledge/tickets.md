# Tickets

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/etkinlik?sekme=biletler`, `/takvim`, `/takvim?tier=…`

| Tier id | Price | Who | Approval | Includes | Explicitly **not** included | Capacity (approved · hold · free) |
|---|---|---|---|---|---|---|
| `pass_student` | $89 | Active student certificate or `.edu` e-mail verification | yes (`approval_required`) | Main Stage, Builder Sessions, Community Networking | Investor-only roundtables | 120 (47 · 9 · 64) |
| `pass_founder` | $289 | Active founder or startup team | no | Main Stage, Founder Sessions, Startup Showcase access, Networking areas, Matchmaking **application** | Guaranteed approved 1:1 investor meeting | 440 (281 · 31 · 128) |
| `pass_investor` | $549 | Angel / VC / LP profile, subject to eligibility check | yes | Main Stage, Investor Lounge, Investor Roundtables, Matchmaking **application** | Guaranteed match with specific founders | 180 (103 · 12 · 65) |
| `pass_community` | $169 | Professionals interested in the ecosystem | no | Main Stage, Open Sessions, Community Networking | Investor Lounge, Invite-only sessions | 260 (151 · 18 · 91) |

Included and excluded are read from the UI's check and minus icons on each card (verified in the DOM on 2026-11-28).

Total 1,000 seats: 582 approved (mock), 70 held, 348 free. Flights, hotel and visa are included in no ticket.

**Segment → recommended ticket** (the UI notes the agent must not infer age or profile itself; the segment comes from the customer):
Founder (Kurucu) → Founder Pass · Investor (Yatırımcı) → Investor Pass · Operator/professional (Operatör) → Community Pass · Student (Öğrenci) → Student Pass.

UI flow per tier: `GET /tickets` + `POST /quotes` → (Student/Investor: eligibility/approval) → customer's explicit yes (`message.received`; confirm is rejected without it) → `POST /ticket-holds` (15 min) → confirm (mock order, `quote_id` + `hold_id`).
