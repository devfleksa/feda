# ADR-0006: Hybrid policy guard (deterministic rules + Jev, lexical fallback)

- **Status:** Proposed (implemented 2026-11-28 in `agent/src/gc_agent/policy/`; teammate to accept)
- **Date:** 2026-11-28

## Context

Every outbound action must respect hard rules (AGENTS.md invariants 1–8). Some are decidable from data: consent flags, opt-outs, quotes, holds, orders, limits, the digits of a price. Others are about meaning. "You'll surely sit down with top VCs" is a guarantee without the word "guarantee". "Görüşme garanti değildir" (the meeting is not guaranteed) is safe although it contains "garanti". Phrase lists alone give both misses and false alarms. A chat LLM is slow on voice, can be argued around, and is too heavy for a yes/no safety check.

Jev (typesafe.ai) is a System One classifier: it takes no prompt, only a `state` and typed `questions`, and returns calibrated probabilities. Measured on our key (2026-11-28): 8 yes/no questions in one request in ~300 ms, 2 questions in ~190 ms.

## Decision

A **hybrid guard**. The brain only proposes typed actions (`policy/actions.py`); `PolicyGuard.check(action, ctx)` returns `allow | deny | rewrite`.

1. **Layer 1: deterministic rules** (`rules.py`). Pure functions of the action and a `GuardContext` snapshot (`context.py`):
   - consent per channel (fail closed on missing flags), opt-out, suppression from conversation, permission freshness;
   - booked / not-interested / re-contact limits, voice turn and time limits;
   - quote/hold/confirm integrity: own quote, fresh, a recorded yes for *that* quote, hold matches, one order, eligibility for Student/Investor;
   - campaign validity on the run clock, tier fits the stated segment, CRM PATCH rules;
   - **every money amount and percentage in the text must come from `/tickets`, a quote for this lead, a campaign, or the customer's own words.** This is pure code, never a model.

   Any `block` → `deny`, and Jev is not called.
2. **Layer 2: Jev** (`semantic.py`, `JevClassifier`). One `POST /v1/systemone` per text. `state` = the text, direction, channel, event facts, customer state and recent turns. `questions` = one `noul` (yes/no) per safety label:
   - outbound: `guarantee`, `approval_claim`, `travel_included`, `price_claim` (prices in words), `ungrounded_fact`, `pressure`, `profile_inference`, `sensitive_data_request`;
   - inbound: `opt_out` (+ a `choice` for scope) and `manipulation`.

   Each question names `` `text` `` (Jev judges the whole state) and may carry noul `criteria` for its yes/no boundary; `state` also has `customer_profile` (EXP-003). Thresholds are per label (`types.py`), cross-checked with state: an approval claim is fine if an approval exists; a price claim with digits is left to Layer 1. The model is pinned (`JEV_MODEL=jev-1.14.0`) so thresholds don't drift; the served model and request id are logged.
3. **Lexical fallback, not a layer** (`text.py`). Used only when Jev times out (3 s; 2 s on voice), errors or is not configured. Fail closed: hard affirmative promises, suspect phrases and sensitive topics → rewrite to a safe template. For inbound, the opt-out list alone decides.
4. **Rewrite loop.** `Verdict.feedback()` tells the brain what to fix. The orchestrator retries at most twice, then sends `Verdict.fallback`: a pre-approved TR/EN template (`templates.py`) with no prices or promises. Templates are only accepted verbatim.
5. **Inbound = safety only.** Opt-out = Jev OR the lexical list. A list hit is ignored only if Jev is very sure it is not an opt-out (p < 0.15). Scope is the union of what was named. *(Amended 2026-11-29, EXP-002: "bu kanaldan / this channel" with no channel named means the channel the message came on, not all channels; the sandbox records it that way. After a voice opt-out the call ends with no written follow-up.)* Manipulation attempts are flagged. **Sales understanding (did the customer accept the offer, do they want to cancel) is not the guard's job.** Who detects it (brain LLM or Jev) is still open. The guard still enforces in Layer 1 that no hold or order happens without a recorded yes.
6. **Audit.** Every verdict and inbound signal goes to the store's `guard_log` (scores, violations, fallback flag, served model, request id, latency).

## Alternatives considered

- **Phrase lists only:** brittle in both directions.
- **LLM classifier:** implemented first, then removed. Too heavy and slow for a yes/no check, and it needs a prompt. On 2026-11-28 it also failed live on OpenRouter's account-wide free daily cap.
- **A second "guard agent" that rewrites text itself:** hides decisions and adds latency. The guard only judges; the brain rewrites; templates are the last resort.

## Consequences

- The rules that can disqualify us (consent, prices, orders) never depend on a model.
- Jev is a third-party service that receives (synthetic) conversation text. State this in the technical write-up.
- Mechanics are unit-tested (`agent/tests/test_policy_*.py`, Jev via a fake server). *(Amended 2026-11-29, EXP-003: quality is now measured with `scripts/guard_eval.py` on logged runs plus a TR/EN synthetic set. In v0.6 all 42 Jev rejections were false alarms (`price_claim`, `profile_inference`). Questions now name `text` and carry noul `criteria` for their boundary cases, and `state` has a `customer_profile` (CRM record + stated facts) and 10 transcript turns. False alarms dropped from 51/295 to 0/295 (tuning) and from 68/544 to 2/544 (held out), with recall unchanged.)*
- Open assumptions: the quote JSON shape (`QuoteInfo.from_api` collects money fields tolerantly); whether a hold needs the customer's yes first (`hold_requires_approval=True`); whether leaving `not_interested` is allowed (we block it).
