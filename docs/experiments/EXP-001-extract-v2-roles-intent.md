# EXP-001: extract prompt v2 (empty roles when unstated; defer vs decline; closings are `other`)

- **Author:** fleksa (with Claude Code)
- **Date / time:** 2026-11-29
- **Agent version before → after:** `extract.v1` → `extract.v2` (on top of `fa4096d`)
- **Run(s):** offline replay of the 19 logged extract inputs from dev run `02074f0b` (v0.2). LLM only; no sandbox calls, no reset.

## Hypothesis

If the extract prompt says that (a) greetings, thanks and an e-mail signature give no role, (b) a time-limited no ("şimdilik", "not right now") is `defer`, and (c) a closing remark with nothing new is `other`, then intent matches the expected label more often and stays stable across runs. The reason: v1 left these cases open, and the model flipped between `info` / `decline` / `other` and added `roles=other` at random.

Why it matters to the engine:
- `decline` → LOST (we stop), `defer` → follow-up in 24 h (`plan.py`).
- After a decline, an `info` intent **reopens** the sale (`step.py:148`). A "thanks" read as `info` could reopen a lost lead.
- A bare `roles=other` is stored as weak and never overrides the CRM, but it is noise in the profile.

## Change

`agent/prompts/extract.v2.md` (copy of v1 plus two edits) and `PROMPT_VERSION = "extract.v2"` in `brain/extract.py`. The schema and the engine are unchanged. `scripts/replay_extract.py` gained `--prompt` and `--json`.

## Method

The same 19 inputs (customer text, recent turns, known facts, offer on the table), exactly as logged in v0.2. Model `gpt-5.6-luna` via the Codex CLI. Four sets of results:

1. **v1 (run):** what v1 returned during the live v0.2 run
2. **v1 replay:** v1 again today
3. **v2 #1** and **v2 #2:** two separate v2 runs

The expected intent was hand-labelled per message. None of the 19 messages states a role, so the expected `roles` is `[]` for all of them.

## Results

| Metric | v1 (run) | v1 replay | v2 #1 | v2 #2 |
|---|---|---|---|---|
| intent = expected | 12 / 19 | 8 / 19 | **19 / 19** | **19 / 19** |
| `roles` wrongly set | 2 / 19 | 2 / 19 | **0 / 19** | 1 / 19 |
| `accepts` (only on #11, the real yes) | ✓ | ✓ | ✓ | ✓ |
| messages differing between the two runs of the same prompt | — | 10 / 19 (v1 vs v1) | — | **2 / 19 (v2 vs v2)** |
| extract errors | 0 | 0 | 0 | 0 |
| latency median / max | — | 5.2 / 7.9 s | 6.1 / 11.7 s | 5.1 / 9.1 s |

| # | Customer said (short) | Expected | v1 (run) | v1 replay | v2 #1 | v2 #2 |
|---|---|---|---|---|---|---|
| 5 | "şimdilik almayı düşünmüyorum" | defer | defer | **decline** | defer | defer |
| 7 | "Teklifi ve fiyatı buraya yazarsanız…" | question | question +roles=other | question | question | question |
| 8 | "Teşekkürler, benim için bu konu tamam." | other | info | **decline** | other | other |
| 10 | "Sağ olun, şimdilik başka sorum yok." | other | info | info | other | other |
| 12 | "Teşekkürler, benim için bu konu tamam." | other | **decline** | **decline** | other | other |
| 13–19 | thanks / no more questions / goodbye (WhatsApp + signed e-mails) | other | info ×3, other ×3, info+roles ×1 | info ×7, +roles ×2 | other ×7 | other ×7, +roles ×1 (#15) |
| 1–4, 6, 9, 11 | questions, "şu an için karar vermeyeceğim", the yes | as expected | ✓ | ✓ | ✓ | ✓ |

The full v2 table, message by message: `evals/reports/replay-02074f0b-extract.v2.md`.

## Failure analysis

- **Remaining noise:** one `roles=other` in 38 v2 extractions (#15, a signed e-mail). It's harmless to decisions, since a weak "other" never overrides the CRM. A code-side fix, if needed: drop a bare `other` role that has no stated occupation.
- **v2 vs v2 differences:** `asks_price` / `requested_tier` on the yes (#11; the named tier matches the offer, so it still books) and the `roles` case above.
- **Caveats:**
  - Small sample: 19 messages, two leads, all Turkish.
  - The expected labels are ours, and the prompt was written after looking at these messages. There's no held-out set, so 19/19 is an upper bound.
  - The real test is the next `/dev/evaluate` run.

## Conclusion / next step

Keep v2. It fixes the one decision-relevant flip (defer vs decline) and closes the "thanks reopens a lost lead" hole, at no cost in latency or errors.

Next:
- Score on `/dev/evaluate` after a dev-run reset, once approved.
- Grow the replay set with English and voice messages from new runs, so later prompt changes are measured on unseen data.
