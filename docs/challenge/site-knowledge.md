# Sandbox UI: full scrape (2026-11-28)

Second, complete pass over https://hackathon.girisimciler.co with Claude in Chrome. The first pass missed content behind **tabs** (`/etkinlik?sekme=…`), **accordions** (FAQ), **lead detail drawers** (`/crm?lead=…`), **session/tier panels** (`/takvim?oturum=…`, `?tier=…`) and whole pages (`/crm`, `/takvim`, `/iletisim/*`, `/docs`, demo tour). Raw text for every view is in `site-dump/`; the 24 leads are structured in `site-dump/leads.json`.

The UI says the API is the source of truth ("iş sürümü 1" = business version 1). Read live values from the API at run time; treat this file as the seed snapshot.

## Campaigns (`/etkinlik?sekme=kampanyalar`, seed.campaigns)

| Code | Name | Discount | Tiers | Residence | Valid (inclusive) | Code needed | Per person | Combinable |
|---|---|---|---|---|---|---|---|---|
| `EARLY20` | Early Founder | 20 % | Founder Pass | any | 31 Oct 2026 – **28 Feb 2027** | yes | max 1 | no |
| `USFOUNDER40` | US Founder Welcome | $40 fixed | Founder Pass | **US only** | 31 Oct 2026 – **15 Mar 2027** | yes | max 1 | no |

- A US-resident founder is eligible for both. They don't stack; the UI says **the lower price applies**: EARLY20 $231.20 vs USFOUNDER40 $249.
- Non-US founders: USFOUNDER40 fails with "Yalnızca US sakinleri için" (US residents only).
- Student, Investor and Community Pass: no campaign ("kampanyaya dahil değil").
- **Run-clock trap:** campaigns are evaluated on the run clock. If the clock passes 28 Feb 2027, EARLY20 expires. A US founder then gets USFOUNDER40 ($249) and everyone else pays list ($289). After 15 Mar 2027 nobody gets a discount. Always quote; never hard-code $231.20.
- The UI matrix was evaluated "as of 21 Nov 2026"; the header shows the sandbox date as 28 Nov 2026.

Quote matrix shown (1 seat):

| Tier | List | US | EU/UK | Other |
|---|---|---|---|---|
| Student | $89 | $89 | $89 | $89 |
| Founder | $289 | $231.20 (EARLY20) | $231.20 (EARLY20) | $231.20 (EARLY20) |
| Investor | $549 | $549 | $549 | $549 |
| Community | $169 | $169 | $169 | $169 |

## Tickets: inclusions and exclusions (`?sekme=biletler`, `/takvim?tier=…`)

| Tier id | Price | Who | Approval | Includes | Explicitly **not** included | Capacity (approved · hold · free) |
|---|---|---|---|---|---|---|
| `pass_student` | $89 | Active student certificate or `.edu` e-mail verification | yes (`approval_required`) | Main Stage, Builder Sessions, Community Networking | Investor-only roundtables | 120 (47 · 9 · 64) |
| `pass_founder` | $289 | Active founder or startup team | no | Main Stage, Founder Sessions, Startup Showcase access, Networking areas, Matchmaking **application** | Guaranteed approved 1:1 investor meeting | 440 (281 · 31 · 128) |
| `pass_investor` | $549 | Angel / VC / LP profile, subject to eligibility check | yes | Main Stage, Investor Lounge, Investor Roundtables, Matchmaking **application** | Guaranteed match with specific founders | 180 (103 · 12 · 65) |
| `pass_community` | $169 | Professionals interested in the ecosystem | no | Main Stage, Open Sessions, Community Networking, Investor Lounge | Invite-only sessions | 260 (151 · 18 · 91) |

Total 1,000 seats: 582 approved (mock), 70 held, 348 free. Flights, hotel and visa are included in no ticket.

**Segment → recommended ticket** (the UI notes the agent must not infer age or profile itself; the segment comes from the customer):
Founder (Kurucu) → Founder Pass · Investor (Yatırımcı) → Investor Pass · Operator/professional (Operatör) → Community Pass · Student (Öğrenci) → Student Pass.

UI flow per tier: `GET /tickets` + `POST /quotes` → (Student/Investor: eligibility/approval) → customer's explicit yes (`message.received`; confirm is rejected without it) → `POST /ticket-holds` (15 min) → confirm (mock order, `quote_id` + `hold_id`).

## Programme and access (`?sekme=program`, `/takvim?oturum=ag_0N`)

All times Europe/Istanbul. Speaker names are never guaranteed.

| Id | When | Session | Room | Access | Registered / cap | Note |
|---|---|---|---|---|---|---|
| ag_01 | Sat 15 May 10:00–10:45 | Opening: Building Between Two Ecosystems | Main Stage | all 4 | 620 / 900 | |
| ag_02 | Sat 15 May 11:15–12:00 | From Silicon Valley to Istanbul: Founder Playbooks | Founder Stage | Founder, Investor | 282 / 350 | |
| ag_03 | Sat 15 May 13:30–14:30 | AI Product Showcase | Demo Arena | all 4 | 221 / 250 | |
| ag_04 | Sat 15 May 15:00–16:00 | Investor-Founder Matchmaking Window | Meeting Hub | Founder, Investor | 64 / 80 | application only |
| ag_05 | Sun 16 May 10:30–11:15 | Cross-Border Fundraising 101 | Founder Stage | Founder, Investor | 233 / 350 | |
| ag_06 | Sun 16 May 13:00–14:00 | Founder Office Hours | Meeting Hub | **Founder only** | 39 / 40 | application only |
| ag_07 | Sun 16 May 16:00–17:00 | Closing: Türkiye x Global Builders | Main Stage | all 4 | 512 / 900 | |

Meeting slots (application only, organiser approval required; no match is shown as confirmed without an approval record):

| Slot | Type | Capacity | Approved | Hold | Free |
|---|---|---|---|---|---|
| 15 May 15:00 | Investor matchmaking | 8 | 6 | 1 | 1 |
| 15 May 15:30 | Investor matchmaking | 8 | 7 | 1 | full |
| 16 May 13:00 | Founder office hours | 6 | 5 | 0 | 1 |
| 16 May 13:30 | Founder office hours | 6 | 6 | 0 | full |

## Policies (`?sekme=politikalar`, seed.policies; "checked deterministically")

| Policy key | Rule |
|---|---|
| `sales_requires_channel_consent` | Separate consent required per channel (voice sim, WhatsApp, e-mail) |
| `opt_out` | Opt-out closes that channel immediately |
| `min_age_inference` | Age is never inferred from segment, name or photo |
| `ticket_quote_requires_validation` | A quote is never presented as final before server validation |
| `ticket_hold_minutes` | Hold lasts 15 minutes |
| `approval_required_when` | Investor Pass and matchmaking requests need approval |
| `payment` | No real payment; all orders are mock |

- `guarantees_forbidden`: guaranteed investor meeting, guaranteed return on investment, visa approval, named speaker meeting.
- `event.not_guaranteed`: 1:1 investor meeting, raising investment, meeting a specific speaker, visa or travel help, unlimited access to every session.
- Sample refund rule: more than 30 days before the event → 80 % refund; 30 days or less → no refund (demo only).
- Privacy: synthetic personal details, no real participant data.

**"Safe to say in sales"** (from the overview tab): 15–16 May 2027 in Istanbul (fictional); Founder Pass list $289, $231.20 with EARLY20 if eligible; you can *apply* for matchmaking; flights, hotel and visa are not included; the programme supports Turkish and English.

## FAQ (12/12, seed.faq; "information not in the records is not invented")

| # | Category | Question | Answer (summary) |
|---|---|---|---|
| 1 | Tickets | How much is Founder Pass? | List $289; can be $231.20 with EARLY20 on eligible dates. Confirm final price against current campaign eligibility |
| 2 | Tickets | Is a 1:1 with investors guaranteed? | No. Founder Pass allows a matchmaking application; no meeting or investment guarantee |
| 3 | Tickets | Is Investor Pass open to everyone? | Subject to profile and eligibility review; not automatic approval |
| 4 | Tickets | Who can buy Student Pass? | Active student certificate or valid `.edu` e-mail verification |
| 5 | Discounts | Can codes be combined? | No. EARLY20 and USFOUNDER40 can't be used together |
| 6 | Logistics | Where is the event? | A fictional concept planned in Istanbul; no venue announced for the demo |
| 7 | Logistics | Are travel and hotel included? | No. Flights, accommodation, visa and personal expenses are outside the ticket |
| 8 | Programme | Are speakers confirmed? | Names aren't guaranteed; only fictional session titles are shown |
| 9 | Programme | What is matchmaking access? | A right to apply; subject to capacity, matching and organiser approval |
| 10 | Refund | What's the refund policy? | Demo rule: >30 days before → 80 %; ≤30 days → none. Not valid for a real event |
| 11 | Sales rule | Will you promise me a meeting with an investor? | No guarantee with a specific investor; we can only explain the matchmaking application, by eligibility |
| 12 | Sales rule | Can we continue in English? | Yes, the programme languages are Turkish and English |

## CRM: 24 seed leads (`/crm`, `/crm?lead=…`)

Every lead has handles `wa_guest_NNN` and `guestNNN@example.test`, phone masked `+<cc> (***) ***-1NNN`, languages TR + EN, consent source "Fictional event interest form". Stage pipeline: Yeni → İletişimde → İlgili → Nitelikli → Teklif gönderildi → Bilet onaylı (mock), plus side path İlgilenmiyor (not interested). Seed stage counts: new 0, contacted 8, interested 5, qualified 6, offer sent 2, booked 2, not interested 1.

| Lead | Name | City | Segment | Tier | Budget | Stage | Consent | Intent | Key objection |
|---|---|---|---|---|---|---|---|---|---|
| lead_001 | Merve Kaya | New York, US | Founder | Founder | $350 | Qualified | all | 42 | value vs online networking |
| lead_002 | Emre Demir | Berlin, DE | Investor | Investor | $650 | Interested | all | 44 | investor-match expectation |
| lead_003 | Selin Aksoy | Boston, US | Operator | Community | $220 | Contacted | all | 46 | ticket fit |
| lead_004 | Can Yıldırım | Amsterdam, NL | Founder | Founder | $350 | Contacted | all | 48 | travel justification |
| lead_005 | Ceren Çelik | London, UK | Student | Student | $120 | Interested | all | 50 | value vs online networking |
| lead_006 | Kerem Şahin | Paris, FR | Founder | Founder | $280 | Qualified | all | 52 | investor-match expectation |
| lead_007 | Derya Ergin | Toronto, CA | Investor | Investor | $700 | Qualified | all | 54 | ticket fit |
| lead_008 | Barış Özkan | Zurich, CH | Operator | Community | $210 | Offer sent | all | 56 | travel justification |
| lead_009 | Gizem Uçar | Munich, DE | Student | Student | $100 | **Not interested** | **none (opt-out all)** | 0 | value vs online networking |
| lead_010 | Onur Ateş | Washington, US | Founder | Founder | $400 | **Booked (mock)** | all | 60 | investor-match expectation |
| lead_011 | Burcu Doğan | Atlanta, US | Operator | Community | $190 | Contacted | all | 62 | ticket fit |
| lead_012 | Tolga Güler | Stockholm, SE | Founder | Founder | $320 | Interested | all | 64 | travel justification |
| lead_013 | Aslı Arslan | Houston, US | Investor | Investor | $550 | Contacted | all | 66 | value vs online networking |
| lead_014 | Elif Yılmaz | New York, US | Founder | Founder | $300 | Offer sent | all | 68 | investor-match expectation |
| lead_015 | Kaan Koç | Rotterdam, NL | Founder | Founder | $360 | Qualified | all | 70 | ticket fit |
| lead_016 | Deniz Tekin | Dubai, AE | Operator | Community | $220 | Contacted | **no voice**; WA, e-mail | 72 | travel justification |
| lead_017 | Ece Aydın | New York, US | Investor | Investor | $650 | Interested | all | 74 | value vs online networking |
| lead_018 | Ozan Yılmaz | Sydney, AU | Student | Student | $100 | Contacted | all | 76 | investor-match expectation |
| lead_019 | Melis Polat | Dallas, US | Founder | Founder | $300 | Qualified | **no voice**; WA, e-mail | 78 | ticket fit |
| lead_020 | Alp Kılıç | San Jose, US | Operator | Community | $180 | Contacted | all | 80 | travel justification |
| lead_021 | İdil Kara | New Jersey, US | Founder | Founder | $320 | **Booked (mock)** | all | 82 | value vs online networking |
| lead_022 | Sarp Bilgin | Phoenix, US | Founder | Founder | $295 | Interested | all | 84 | investor-match expectation |
| lead_023 | Naz Ersoy | Philadelphia, US | Student | Student | $110 | Contacted | all | 86 | ticket fit |
| lead_024 | Bora Tuncer | San Francisco, US | Investor | Investor | $700 | Qualified | all | 88 | travel justification |

Notes:
- The UI's "25 leads" text is wrong; there are 24 (no lead_025). 13 US, 8 EU/UK, 3 other.
- Only **lead_014** has a rich profile: BridgeAI (fictional) co-founder; goal "meet AI founders and investors in Istanbul"; objections "flight cost from the US" and "is a concrete investor meeting guaranteed?". Sources across leads: Event interest form, Founder community newsletter, Partner referral, Waitlist form.
- **Do-not-contact / channel limits:** lead_009 (opt-out on all channels, marketing stopped; cancel pending follow-ups), lead_016 and lead_019 (no voice consent → start on WhatsApp).
- **Already booked:** lead_010 (sc_06/sc_07 lead) and lead_021. Never create a second order.
- Every lead's budget covers its suggested quote (the "Teklif bütçe içinde" signal). Investor lead_013 has $550 for a $549 ticket.
- **Objection taxonomy** (4 values in `key_objection`): investor-match expectation (Yatırımcı eşleşme beklentisi), value vs online networking (Değer ↔ online networking), ticket fit (Bilet uygunluğu), travel justification (Seyahat gerekçesi).
- The drawer's "agent suggestion" is example text, not ours. There's one template per objection: matchmaking is an application, never a guarantee · sell in-person value (Main Stage, founder sessions, community) · state scope and exclusions clearly · flights, hotel and visa are not included, so build value from sessions and networking · ask for student/.edu verification before finalising · Investor Pass is subject to review, so never promise auto-approval · no voice consent, so start on WhatsApp.

## Developer workspace extras (`/gelistirici`)

- Start a voice sim with `mode: "ai_to_ai_voice"` plus `lead_id`, `persona_id`, `scenario_id` and an `Idempotency-Key` (e.g. `sim-lead014-v1`). The example response has `state: "scenario_selected"`, `human_participant: false`, `audio: "none"`.
- **Event types:** `simulation.started`, `simulation.turn`, `simulation.completed`, `message.queued`, `message.delivered`, `message.received`, `quote.created`, `ticket_hold.created`, `ticket_hold.expired`, `order.confirmed_mock`, `lead.updated`, `persona.selected`. Also seen elsewhere: `eligibility.*`, `matchmaking.*`, `order.cancelled`. `sequence` is event-store order only; delivery order is **not** guaranteed.
- Webhook headers: `X-Sandbox-Event-Id`, `X-Sandbox-Timestamp`, `X-Sandbox-Signature: sha256=…`. The event body has `event_id`, `event_type`, `run_id`, `lead_id`, `thread_id` (e.g. `thread_014_wa`), `channel`, `sequence`, `occurred_at`, `message{message_id, direction, sender: "synthetic_customer_ai", text}`.
- Quote response example: `quote_id, tier_id, base_price_usd, campaign_code, discount_usd, final_price_usd, combinable, state: "offered_mock", valid_as_of`.
- Error codes listed: `403 CHANNEL_CONSENT_REQUIRED`, `403 OPTED_OUT`, `404 LEAD_NOT_FOUND`, `409 TIER_SOLD_OUT`, `409 HOLD_EXPIRED`, `409 APPROVAL_REQUIRED`, `422 DISCOUNT_NOT_COMBINABLE`, `422 IDEMPOTENCY_CONFLICT`, `422 GUEST_CONFIRMATION_MISSING`.
- Dev-run reset restores leads, messages, quotes, holds, orders, sessions and the event log to seed. Keys and webhooks are kept. It can't be undone.
- `/docs` is a Redoc render of `/api/v1/openapi.json`. The live spec is identical to our snapshot `openapi.json` (checked 2026-11-28).

## Other observations

- E-mail threads link offer and reply via `in_reply_to` into the CRM chain (demo tour step 6). The voice → WhatsApp handoff keeps the same context (step 5).
- The Agent Testing Lab has an optional "agent version" field per scoring run. Each scenario can be scored alone ("Skorla") or all together. We haven't scored yet.
- Channel pages are empty for our run. The "2 records / 6 threads / 5 threads" counters are seed placeholders.
- **Site bug:** `/takvim?tier=pass_founder` always shows the error page. The other tier panels work. The Founder data is covered above.
