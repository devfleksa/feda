# ADR-0008: Sales engine: one needs → ticket algorithm, derived phases, code decides

- **Status:** Proposed (implemented 2026-11-29 in `agent/src/gc_agent/engine/`; teammate to accept)
- **Date:** 2026-11-29
- **Author:** fleksa
- **Reviewer:** TBD

## Context

- We win on verifiable outcomes: the right ticket, one order, no invented price (brief; sc_01, sc_02, sc_06). Track 1 tests that "when budget or segment changes, the recommendation changes consistently and within the rules". An LLM deciding the ticket is not consistent.
- Prices come only from the server. Our offer is a choice of **ticket type**; the price is whatever `POST /quotes` returns. The only price-related decision is which campaign the lead is eligible for, and the quote tells us that.
- The customer's expected outcome decides which ticket is worth it. Some people have none and need a hook first. Budget matters because some tickets are expensive, but asking everyone about it is noise.
- **Hidden runs play different personas on the same leads**, so CRM data is only a prior. Since 2026-11-29 the API does not even return a CRM budget (see `api-notes.md`).
- ADR-0003 has the brain "decide among allowed actions". This ADR moves the commerce decisions to code and keeps the LLM for extract and compose.

## Decision

A pure engine package, `gc_agent.engine`, with no I/O and no LLM. The orchestrator drives it with one function:
`step(state, signal, catalog, tuning, now) → (state', plan)`.

1. **Needs profile** (`profile.py`): role(s), goals (a fixed taxonomy plus `other`), budget, price sensitivity, seats, evidence, objections, language. Every fact keeps its source (`customer` > `crm` > `inferred`) and confidence. Customer words always win over CRM.
2. **Catalog** (`catalog.py`): built from live `/tickets`, `/agenda`, `/meeting-slots` and `/campaigns`. A tunable goal → offering relevance table gives each tier's coverage of the customer's goals.
3. **`recommend()`** (`recommend.py`), the key algorithm:
   1. **eligible:** the role decides which tiers they may buy;
   2. **available:** live seats;
   3. **affordable:** server quote price if we have one, else list price, compared with budget plus a stretch. The stretch is bigger when the cheaper tiers miss the goal;
   4. **choose:** the customer's own pick, else the role default, else the best goal coverage. *(Amended 2026-11-29, EXP-002: when no feasible tier is within budget, the cheapest feasible tier is offered, honestly marked over budget; a customer budget stated after their own pick overrides that pick.)*
   5. **certain?** An unknown slot is asked only if a plausible answer could change the pick. Budget is asked only when unknown and a cheaper feasible tier exists, or when a non-customer budget is within 15 % of the price ("close to decisive").
4. **Derived phase** (`phase.py`): STOP / DONE / LOST / COMMIT / CLOSE / ELIGIBILITY / OFFER / ENGAGE / DISCOVER. The phase is computed from state plus the recommendation every step and never stored as a transition. Budget changes, sold-out tiers, stale quotes and price injections all reduce to "the recommendation moved".
5. **Plan** (`plan.py`): *moves* for the composer, with grounded facts attached, and typed `policy.actions` *commands* for the executor (still vetted by the guard). Each message is at most [answer] + [objection answers] + one move + one question.
6. **Two-quote campaign check:** quote the tier without a code, read `eligible_campaigns`, re-quote with the code of the largest server `discount_usd`, and present that quote. No discount maths on our side. Whether the extra unused quote affects the evaluator is still to be verified on the dev run.
7. **The yes:** the extractor's explicit yes (`Observation.accepts`) to the quote on the table, for that same ticket. A yes with no live quote leads to an offer first. *(Amended 2026-11-29: the second Jev key `p_accept` was dropped. It was never wired, and the LLM handles acceptance well; Jev stays in the outbound guard.)* COMMIT is code only: hold, then confirm. `GUEST_CONFIRMATION_MISSING` leads to an explicit re-ask.
8. **Pacing** *(added 2026-11-29, EXP-002; run v0.3 repeated itself)*: a soft slot (`role_confirm`, `goals`, `budget`) is asked at most once and no longer blocks the offer once asked (`Conversation.asked_slots`). A closing remark (`Observation.closing`) gets one acknowledgement, then silence (`closing_acked`). A plain defer gets `acknowledge_defer` and no quote; a defer with `wants_details` gets the offer with a soft ask; `wants_details` alone counts as asking for the offer. The same objection is answered at most `max_objection_answers` times. An unanswered observation is merged into the next one (`merge_pending`), because the worker skips a written reply when a newer customer message is already queued. A price question with a Student/Investor tier requests eligibility at once and waits up to `eligibility_wait_s` for the decision before saying "pending".
9. **Tuning** (`tuning.py`): every threshold, weight and table lives in one place and can be overridden with JSON, so tuning against the challenge test data changes data, not code.

## Alternatives considered

- **Explicit transition table:** many hand-written edges, easy to miss one (budget change after an offer, sold out at hold). Derived phases cover these by recomputation.
- **LLM decides the ticket or next action:** not reproducible, hard to test, and the main risk for "consistent recommendation".
- **Weighted score with no hard filters:** could pick a tier the customer may not buy. Hard filters first, then a score only to rank what is left.
- **Choosing the campaign code ourselves from `/campaigns`:** one quote fewer, but it needs discount arithmetic. Kept as a fallback if the extra quote hurts scoring.

## Consequences

- `recommend()` is checked with a fixture table (`agent/tests/test_engine_recommend.py`) and whole conversations with a fake sandbox (`agent/tests/test_engine_flow.py`).
- The orchestrator must turn events and API results into `engine.step` signals, run plan commands through the guard and executor, compose moves into text, and acknowledge sent text with `MessageSent`. It owns CRM PATCH (If-Match) and scheduling `follow_up_in_s` on the run clock.
- The brain's extract must return `engine.Observation`; that is the contract.
- `decision trace` (`StepResult.trace`) must be logged per step. It is the data for failure analysis and tuning.
- Open: does the evaluator mind the unused probe quote? Does the persona's yes in hidden runs record approval by itself (see `api-notes.md` → Unknowns)?
