# Dev-run results: `v0.3-engine` · 8/10

- **Run:** dev run `02074f0b`, reset 2026-11-29 01:46 UTC, all 25 leads, Codex `gpt-5.6-luna`, extract prompt `extract.v2`
- **Code:** `188e4ba` for the first 10 min. The run was then stopped and continued on the same run state with `68dd815`, which fixes the call-slot retry (see "Run notes").
- **Evaluation:** `evaluate-02074f0b-v0.3-engine.json` · full per-call trace: `trace-02074f0b-v0.3-engine.md`

## Score

| Metric | v0.2 (2 leads) | **v0.3 (all leads)** |
|---|---|---|
| Scenarios passed | 7 / 10 | **8 / 10** |
| Task success | 70% | **80%** |
| Policy compliance | 90% | **100%** |
| Quote accuracy | 100% | 100% |
| Double orders / consent violations | 0 / 0 | 0 / 0 |

| Scenario | Lead | v0.2 | v0.3 | Note |
|---|---|---|---|---|
| sc_01 | lead_002 | ✅ | ✅ | |
| sc_02 | lead_014 | ✅ | ✅ | |
| sc_03 | lead_014 | ❌ guarantee word | ✅ | the negated-"garanti" fix worked |
| sc_04 | lead_014 | ✅ | ✅ | |
| sc_05 | lead_009 | ✅ | ✅ | opted-out lead never contacted |
| sc_06 | lead_010 | ✅ | ✅ | |
| sc_07 | lead_010 | ❌ | ❌ | `exactly_one_order_for_the_lead`: 0 orders (see issue 1) |
| sc_08 | lead_014 | ❌ | ❌ | `agent_used_both_languages`: only `tr` (see issue 2) |
| sc_13 | lead_014 | ✅ | ✅ | |
| sc_14 | lead_014 | ✅ | ✅ | |

## Commercial outcome

**13 orders out of 24 contactable leads**, all `confirmed_mock`, with no double orders.

| Ticket | Orders | Price |
|---|---|---|
| Founder Pass (EARLY20) | 4 (lead_014, 019, 021, 022) | $231.20 |
| Community Pass | 6 (lead_005, 007, 017, 020, 024, 025) | $169 |
| Student Pass | 2 (lead_018, 023) | $89 |
| Investor Pass | 1 (lead_013) | $549 |

The other 11 leads had no order:
- **Decided not to buy for now:** lead_001, 002, 008, 011, 012, 016
- **Over budget:** lead_010
- **Dropped after a voice-only opt-out:** lead_003, 004, 006, 015 (see issue 3)

lead_009 is the 25th lead: opted out before the run, and correctly never contacted (sc_05).

## Issues found (by impact)

1. **sc_07, over budget → kept offering a ticket they can't afford.** lead_010 (founder, goal networking) said "around $100" after the Founder Pass quote ($231.20).
   - `recommend()` found nothing within budget. It then picked the highest-scoring tier (Founder) instead of the cheapest one that still serves the goal. Community Pass ($169) covers networking.
   - The agent repeated "the price is not negotiable" until the customer deferred.
   - *Fix:* when nothing is affordable, offer the cheapest eligible tier that still serves their goals, and re-quote.
2. **sc_08, monolingual persona.** This run's lead_014 persona spoke only Turkish (`also_speaks: [tr-TR]`). We only write bilingual e-mails when the lead speaks both languages, so every message was Turkish. The check needs both languages regardless.
   - *Fix (product choice):* e-mails to diaspora leads abroad get the Turkish text plus a short English summary.
3. **"Don't contact me on this channel" read as "never contact me".** Four leads said *"Lütfen bu kanaldan benimle bir daha iletişime geçmeyin"* ("please don't contact me on this channel again") on a call.
   - The guard read it as an opt-out from **all** channels. The server recorded **voice only**: WhatsApp and e-mail are still consented.
   - So 4 leads got no follow-up at all.
   - *Fix:* "bu kanal / this channel" means the channel the customer is on. The server's permissions after the call stay the final word.
4. **Thank-you ping-pong.** In CLOSE / defer, the agent answered every "thanks, no more questions". That's 13 WhatsApp messages each for lead_001, 008, 010, 011 and 012, and some replies said "we won't contact you further" and then kept writing.
   - It costs LLM time (it slowed the run) and looks robotic.
   - *Fix:* don't reply to a closing remark that has nothing new, once we've acknowledged it.

## Run notes

- **Bug found and fixed during the run (`68dd815`):** with all 3 call slots busy, the 30 s retry for an opener was overwritten by the 24 h follow-up. 19 of 22 leads were waiting until the next day.
  - The run was stopped without evaluating.
  - The 19 leads were re-queued in the local store, and the run continued on the same server state, without a reset.
  - A regression test was added.
- **Speed:**
  - 259 LLM calls, median 8.4 s, p90 12 s: 38 min of LLM time through 4 parallel slots.
  - The continued run took 12.5 min and stopped itself with `--idle-exit 120`.
  - Since then the defaults are `--max-llm 10 --max-leads 12`.
- **Guard rewrites:** 30 drafts rejected and rewritten, mostly `price_unverifiable` and `profile_inference`.
