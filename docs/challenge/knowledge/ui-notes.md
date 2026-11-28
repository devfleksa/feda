# UI observations and known site bugs

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/iletisim/*`, `/testler`, demo tour

- E-mail threads link offer and reply via `in_reply_to` into the CRM chain (demo tour step 6). The voice → WhatsApp handoff keeps the same context (step 5).
- The Agent Testing Lab has an optional "agent version" field per scoring run. Each scenario can be scored alone ("Skorla") or all together. We haven't scored yet.
- Channel pages are empty for our run. The "2 records / 6 threads / 5 threads" counters are seed placeholders.
- **Site bug:** `/takvim?tier=pass_founder` always shows the error page. The other tier panels work. The Founder data is in [tickets.md](tickets.md) and [campaigns.md](campaigns.md).
