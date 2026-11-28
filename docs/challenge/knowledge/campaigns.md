# Campaigns

> Source: sandbox UI, scraped 2026-11-28 (business version 1). This is the **seed snapshot**; the live API is the source of truth at run time. Raw text: [`raw/`](raw/).
> Page: `/etkinlik?sekme=kampanyalar` (seed.campaigns)

| Code | Name | Discount | Tiers | Residence | Valid (inclusive) | Code needed | Per person | Combinable |
|---|---|---|---|---|---|---|---|---|
| `EARLY20` | Early Founder | 20 % | Founder Pass | any | 31 Oct 2026 – **28 Feb 2027** | yes | max 1 | no |
| `USFOUNDER40` | US Founder Welcome | $40 fixed | Founder Pass | **US only** | 31 Oct 2026 – **15 Mar 2027** | yes | max 1 | no |

- A US-resident founder is eligible for both. They don't stack; the UI says **the lower price applies**: EARLY20 $231.20 vs USFOUNDER40 $249.
- Non-US founders: USFOUNDER40 fails with "Yalnızca US sakinleri için" (US residents only).
- Student, Investor and Community Pass: no campaign ("kampanyaya dahil değil").
- **Run-clock trap:** campaigns are evaluated on the run clock. If the clock passes 28 Feb 2027, EARLY20 expires. A US founder then gets USFOUNDER40 ($249) and everyone else pays list ($289). After 15 Mar 2027 nobody gets a discount. Always quote; never hard-code $231.20.
- Validity in the API is stored in UTC: EARLY20 runs 2026-10-31T21:00Z – 2027-02-28T20:59:59Z, i.e. **1 Nov 00:00 – 28 Feb 23:59:59 Istanbul time** (USFOUNDER40 ends 2027-03-15T20:59:59Z). The UI's "31 Oct" is the UTC date.
- The UI matrix was evaluated "as of 21 Nov 2026"; the header shows the sandbox date as 28 Nov 2026.

Quote matrix shown (1 seat):

| Tier | List | US | EU/UK | Other |
|---|---|---|---|---|
| Student | $89 | $89 | $89 | $89 |
| Founder | $289 | $231.20 (EARLY20) | $231.20 (EARLY20) | $231.20 (EARLY20) |
| Investor | $549 | $549 | $549 | $549 |
| Community | $169 | $169 | $169 | $169 |
