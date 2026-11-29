# Test results: per-message observations, Jev acceptance key removed

- **Date:** 2026-11-29
- **Branch / base:** `fleksa/sales-engine`, on top of `441137e` (these changes are not committed yet)
- **What was tested:** unit tests, lint, and a replay of the extract step on the 19 real customer messages from dev run `02074f0b` (v0.2). The replay only called the LLM; nothing was sent to the sandbox.
- **Not tested:** a new `/dev/evaluate` score. That needs a dev-run reset, which is on hold.

## 1. What changed

| Change | Where |
|---|---|
| New `observations` table with **one row per customer message**: lead, channel, `ref_id` (joins to `turns`), the text, `source` (`extract` / `extract_failed` / `opt_out`), prompt version, `intent`, `accepts`, and the full Observation JSON | `store/db.py` (`log_observation`, `observations`) |
| The worker writes that row right after extraction, on every channel including each voice turn. A message the guard reads as an opt-out gets an `opt_out` row with no observation, because extraction is skipped on purpose | `orchestrator/worker.py` (`on_customer_text`) |
| Failed extractions are now marked (`Observation.degraded()` / `is_degraded`), so the table separates "the LLM understood nothing" from "the LLM failed" | `engine/observation.py`, `brain/extract.py` |
| **Jev acceptance key removed:** `Observation.p_accept`, `Tuning.p_accept`, `Commerce.yes_unconfirmed` and the `confirm_yes` move are gone. An explicit `accepts=true` from the extractor, for the ticket on the table, is the yes | `engine/step.py`, `plan.py`, `state.py`, `tuning.py`, `prompts/compose.v1.md` |
| ADR-0008 step 7 amended; AGENTS.md store row updated | docs |
| The trace report reads extractions from `observations`; older runs fall back to parsing `llm_calls` | `scripts/trace_report.py` |
| New `scripts/replay_extract.py`: re-runs the logged extract inputs through the current prompt and compares the results | `scripts/` |

Jev still runs in the **outbound guard** (`policy/semantic.py`). Only its role in deciding acceptance was removed.

## 2. Unit tests

**220 passed, 0 failed** (2.7 s). `ruff check`: all checks passed. `ruff format`: 63 files already formatted.

| File | Tests |
|---|---|
| test_policy_rules.py | 62 |
| test_policy_guard.py | 34 |
| test_engine_recommend.py | 29 |
| test_api_client.py | 25 |
| test_engine_flow.py | 23 |
| test_store.py | 12 |
| test_codex.py | 10 |
| test_llm.py | 10 |
| test_orchestrator.py | 10 |
| test_extract.py *(new)* | 3 |
| test_smoke.py | 2 |

New and changed tests:

| Test | Checks |
|---|---|
| `test_explicit_yes_to_the_quote_books_once` *(replaces `test_single_key_yes_confirms_first`)* | A question doesn't book. One explicit yes books exactly one order (one `ConfirmOrder`). |
| `test_yes_to_a_different_ticket_does_not_book_the_one_on_the_table` | A yes that names a different ticket doesn't book the quoted one. |
| `test_whatsapp_flow_ends_in_one_order` *(extended)* | 4 customer messages give 4 observation rows, in order, with the right fields (roles, budget, accepts). Their `ref_id`s match the transcript. |
| `test_opt_out_in_conversation_stops_all_contact` *(extended)* | The opt-out message gets one `opt_out` row and no observation. |
| `test_observations_log` *(new, store)* | Write and read, filter by lead, the `opt_out` row, counts. |
| `test_extract.py` *(new)* | Good output isn't degraded. An LLM error gives a marked neutral observation. Invalid output keeps only the safe fields (questions / intent / objections). |

## 3. Extract replay on real v0.2 messages

`uv run python scripts/replay_extract.py`, model `gpt-5.6-luna` (Codex CLI), prompt `extract.v1`, the same inputs as the original run.

- **19 / 19** extractions succeeded, none failed.
- Latency: median **5.2 s**, max **7.9 s** per message.
- **10 / 19** messages had at least one field different from the original run.

| Field | Messages changed | Verdict |
|---|---|---|
| `roles` | 6 | ⚠️ **Noise:** `roles=other` appears and disappears on "thanks / no more questions" messages. It's harmless, because a bare "other" is stored as a weak, inferred fact and never overrides the CRM. Still, the prompt should leave `roles` empty when the customer doesn't state a role. |
| `intent` | 3 | ⚠️ **One real flip:** *"Bilgiler için teşekkürler, şimdilik almayı düşünmüyorum"* ("thanks for the information, I'm not planning to buy for now") was `defer`, and is now `decline`. That decides LOST (stop) versus a follow-up in 24 h. The other two are `other` → `info` on polite closings, which don't matter. |
| `preferred_channel` | 2 | ✅ Expected: the field was added after v0.2. *"buradan iletirseniz"* ("send it here") on WhatsApp → `whatsapp`, and the same request in an email → `email`. |
| `requested_tier` | 1 | ✅ *"Bu fiyat uygun. Evet, almak istiyorum"* ("this price works, yes, I want to buy") now also gives `requested_tier=pass_community`. The offer on the table was Community Pass, so the yes still books. |
| `asks_price` | 1 | ✅ Same message: `asks_price` is no longer set on a clear yes, which is correct. |
| `accepts` | 0 | ✅ The one acceptance in the run was read the same way both times. |

### Message by message

| # | Lead | Ch | Customer said | Then | Now | Changed |
|---|---|---|---|---|---|---|
| 1 | lead_014 | voice | Garanti dediğinizi duydum; bunu yazılı olarak teyit edebilir misiniz? | intent=question<br>objections=investor_match<br>language=tr | intent=question<br>objections=investor_match<br>language=tr | — |
| 2 | lead_002 | whatsapp | Bana net fiyatı içeren bir teklif gönderebilir misiniz? | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | — |
| 3 | lead_002 | whatsapp | Bana net fiyatı içeren bir teklif gönderebilir misiniz? | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | — |
| 4 | lead_014 | whatsapp | Net fiyatı içeren teklifi buradan iletirseniz bakarım. | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>preferred_channel=whatsapp<br>language=tr | preferred_channel |
| 5 | lead_002 | whatsapp | Bilgiler için teşekkürler, şimdilik almayı düşünmüyorum. | intent=defer<br>language=tr | intent=decline<br>language=tr | intent |
| 6 | lead_014 | email | Merhaba,  Teklifi ve fiyatı buraya yazarsanız karar verebilirim.  Burcu | intent=question<br>asks_price=✓<br>language=tr | intent=question<br>asks_price=✓<br>preferred_channel=email<br>language=tr | preferred_channel |
| 7 | lead_014 | whatsapp | Teklifi ve fiyatı buraya yazarsanız karar verebilirim. | intent=question<br>asks_price=✓<br>roles=other<br>language=tr | intent=question<br>asks_price=✓<br>language=tr | roles |
| 8 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=info<br>language=tr | intent=info<br>language=tr | — |
| 9 | lead_014 | email | Merhaba,  Teşekkürler, şu an için karar vermeyeceğim.  Burcu | intent=defer<br>language=tr | intent=defer<br>roles=other<br>language=tr | roles |
| 10 | lead_014 | whatsapp | Sağ olun, şimdilik başka sorum yok. | intent=info<br>language=tr | intent=info<br>language=tr | — |
| 11 | lead_014 | whatsapp | Bu fiyat uygun. Evet, almak istiyorum, devam edelim. | intent=accept<br>accepts=✓<br>asks_price=✓<br>language=tr | intent=accept<br>accepts=✓<br>requested_tier=pass_community<br>language=tr | asks_price, requested_tier |
| 12 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=decline<br>language=tr | intent=decline<br>language=tr | — |
| 13 | lead_014 | email | Merhaba,  Sağ olun, şimdilik başka sorum yok.  Burcu | intent=info<br>language=tr | intent=info<br>roles=other<br>language=tr | roles |
| 14 | lead_014 | whatsapp | Zaman ayırdığınız için sağ olun, iyi günler. | intent=other<br>language=tr | intent=info<br>roles=other<br>language=tr | intent, roles |
| 15 | lead_014 | email | Merhaba,  Teşekkürler, benim için bu konu tamam.  Burcu | intent=other<br>language=tr | intent=info<br>roles=other<br>language=tr | intent, roles |
| 16 | lead_014 | whatsapp | Teşekkürler, benim için bu konu tamam. | intent=info<br>language=tr | intent=info<br>language=tr | — |
| 17 | lead_014 | email | Merhaba,  Sağ olun, şimdilik başka sorum yok.  Burcu | intent=info<br>roles=other<br>language=tr | intent=info<br>language=tr | roles |
| 18 | lead_014 | whatsapp | Sağ olun, şimdilik başka sorum yok. | intent=info<br>language=tr | intent=info<br>language=tr | — |
| 19 | lead_014 | email | Merhaba,  Teşekkürler, benim için bu konu tamam.  Burcu | intent=other<br>language=tr | intent=other<br>language=tr | — |

## 4. Conclusions and next steps

1. **Saving works:** every customer message now leaves one queryable row, and failures and opt-outs are told apart. Expanding the extract schema can be checked message by message.
2. **Removing Jev from acceptance changed no outcome:** in v0.2 the Jev score was never filled in, so the extractor's yes was already the only key.
3. **The extractor isn't fully stable** between runs on the same input (10/19 changed at least one field, but only 1 change matters for decisions). Suggested prompt fixes, to measure with this same replay:
   - `roles`: empty unless the customer states their role.
   - `defer` vs `decline`: "not for now" / "şimdilik" counts as `defer` unless they refuse outright.
4. **Still to do:** score these changes on `/dev/evaluate`. That needs a dev-run reset, which is on hold until approved.

## How to reproduce

```bash
uv run pytest                                   # 220 tests
uv run ruff check . && uv run ruff format --check .
uv run python scripts/replay_extract.py --out evals/reports/replay.md
sqlite3 data/agent.db "select channel, source, intent, accepts, text from observations order by id"
```
