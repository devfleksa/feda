# CRM: the 24 seed leads

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/crm`, `/crm?lead=lead_NNN` · structured: [`raw/leads.json`](raw/leads.json)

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
- The drawer's "agent suggestion" is example text, not ours. The templates depend on objection and segment (not one per objection): matchmaking is an application, never a guarantee · sell in-person value (Main Stage, founder sessions, community) · state scope and exclusions clearly · flights, hotel and visa are not included, so build value from sessions and networking · ask for student/.edu verification before finalising · Investor Pass is subject to review, so never promise auto-approval · no voice consent, so start on WhatsApp.
