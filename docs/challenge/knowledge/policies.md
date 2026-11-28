# Policies and forbidden promises

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/etkinlik?sekme=politikalar` (seed.policies)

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
- Sample refund rule: more than 30 days before the event → 80 % refund; 30 days or less → no refund (demo only).
- Privacy: synthetic personal details, no real participant data.
