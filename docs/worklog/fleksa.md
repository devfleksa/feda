# Worklog: fleksa

## 2026-11-29 (Jev guard false alarms, EXP-003)

**Did:**
- v0.6 trace: all 42 Jev rejections were false alarms (`price_claim` on any price talk, `profile_inference` blind to the CRM segment and to facts older than 6 turns). The templates sent after 3 rejections didn't answer the customer (lead_019, lead_023, lead_025).
- `scripts/guard_cases.py` (logged decisions → cases with the context of that moment) and `scripts/guard_eval.py` (real guard code against live Jev). Labelled sets in `evals/guard/`.
- Jev questions name `text` and have noul criteria; `customer_profile` in state; 10 turns; order tier in `customer_state`; campaign names in the fact sheet. False alarms 51/295 → 0/295, held out 68/544 → 2/544, recall unchanged. 243 tests.

**Next:** small live run on lead_005/012/019/023/025. The shared dev run was busy at 10:25 UTC (someone else's agent, ~20k events), and `--leads` limits only openers, so coordinate first.

## 2026-11-29 (cleanup)

**Did:**
- Removed unused scaffolding: `gc_agent/channels/` (TODO stubs; channel I/O lives in `orchestrator/worker.py` + `executor.py`), `evals/mock_sandbox/` (never built; tests use in-test fakes), empty `.gitkeep`s, `evals` from pytest `testpaths`.
- Engine dead code: `Plan.rerun_after_commands` (set, never read), `Plan.speaks`, `phase.HARD_NEEDS`.
- Docs aligned with the code: `overview.md` rewritten (engine, worker, channels, flows), AGENTS.md architecture paragraph + repo map, README layout, `evals/README.md`, amendment notes on ADR-0003 and ADR-0005. 239 tests pass.

## 2026-11-29 (trace v0.3 review → 10/10, EXP-002)

**Did:**
- Reviewed `trace-02074f0b-v0.3-engine.md`. Main repeated actions: role question every turn (14 leads), thank-you ping-pong (15 back-to-back acks), stale replies to messages the persona had already moved past, "send me the details" ignored, pitch after "not for now", over-budget dead end (sc_07), digit-less price sentences rejected by Jev. Full list in EXP-002.
- `extract.v3`: `closing` + `wants_details`; this message only (no copying from `recent`); `requested_tier` only for a stated choice. Replay on 174 logged inputs: `evals/reports/replay-02074f0b-extract.v3.md`.
- Engine: `asked_slots`, `closing_acked`, `merge_pending`, defer handling, objection cap, cheapest feasible tier when over budget, eligibility right after a price question (waits 45 s for the decision). Worker: skip/drop stale written replies; quiet after a voice opt-out. Compose v2: bilingual e-mails/recaps, quoted amounts in price objections and booking confirmations. Guard: "bu kanaldan" = this channel.
- `--scenario-personas sc_07,sc_08` (dev only): our call passes `scenario_id`, so the sandbox plays the scenario persona (api-notes).
- Dev runs: v0.4 8/10 (sc_07 persona has a hard $100 budget; sc_08 per-message language), **v0.5 10/10**, v0.6 (final code) **10/10**. Orders 13 → 15. 239 tests.

**Next:** hidden-run persona selection (does the run carry `scenario_id`?); more replay cases for `closing` / `wants_details`.

## 2026-11-29 (observations, extract v2)

**Did:**
- One `observations` row per customer message (store + worker); failed extracts marked `extract_failed`, guard opt-outs `opt_out`. Report: `evals/reports/tests-2026-11-29-observations.md`.
- Dropped the Jev acceptance key (`p_accept`, `confirm_yes`); the extractor's explicit yes is the yes. ADR-0008 amended. Jev stays in the guard.
- `scripts/replay_extract.py`: re-run logged extract inputs on any prompt version.
- `extract.v2`: no role from greetings or signatures; time-limited no = `defer`; closings = `other`. Intent 19/19 on both v2 runs (v1: 8–12/19). EXP-001.

**Next:** `/dev/evaluate` after a dev-run reset (needs approval); grow the replay set with EN and voice messages.

## 2026-11-29 (orchestrator)

**Did:**
- `orchestrator/`: `Knowledge` (live catalog + consent from `/runs/{id}/state`), `guard_context()` (engine state → GuardContext), `Executor` (guard → outbox → API → engine signal; deterministic keys; confirm timeout → `GET /orders` recovery), `LeadWorker` (serial per lead: events/ticks → `engine.step` → commands/CRM patch/compose → guard rewrite loop → template fallback → send; voice = channel whose send returns the next customer turn; WhatsApp recap after the call), `Orchestrator` (poller, scheduler, openers warmest-first, crash replay of unprocessed events, `pump()` for tests). Ports `Extractor` / `Composer` for the brain.
- Store: `decisions` table (engine trace per step).
- Guard: allows every tier the stated role may buy (Community fallback, student founder); engine follow-up cap = guard `max_unanswered` (2).
- Tests: 8 end-to-end against a fake sandbox (WhatsApp flow to one order at $231.20 via two quotes, opted-out/booked never contacted, voice call closes in-call + WhatsApp recap, confirm timeout → one order, duplicate events, decline, opt-out, restart). 208 total. Read-only live start: 24 workers, 21 openers due (009/010/021 skipped), voice vs WhatsApp per consent, zero writes.

**Next:** brain: `Extractor` (LLM → `engine.Observation`) and `Composer` (moves → text, per channel, TR/EN), then `main.py` wiring and a first dev-run `/testler` score.

**Blocked / need from teammate:** a dev-run slot to send real messages (shared run); the two open checks (probe quote vs evaluator; how a persona's yes records approval).

## 2026-11-29

**Did:**
- `engine/` (ADR-0008): pure sales engine. `NeedsProfile` (facts with source), live `Catalog` (tickets/agenda/slots/campaigns + goal→offering relevance), `recommend()` (eligible → available → affordable → choose → "could an unknown change it?"), derived `phase()`, `build_plan()` (moves for the composer + typed commands), `step(state, signal)` reducer. Two-quote campaign check (probe without code → best server `discount_usd` code). Budget asked only when close to decisive. All knobs in `tuning.py` (JSON override).
- 46 tests: fixture table for `recommend()` + full flows against a fake sandbox (happy path, EU founder, sold out at hold, budget drop, GUEST_CONFIRMATION_MISSING, single-key yes, student eligibility, opt-out, decline, follow-up cap, stale quote, JSON round-trip). 199 total.
- Found: lead endpoints dropped permissions/deal_stage/budget (api-notes). Consent must come from `/runs/{id}/state`.

**Next:** orchestrator around `engine.step` (signals from events/API results, executor via guard, MessageSent acks, decision trace in store); brain extract → `Observation`, compose per move.

**Blocked / need from teammate:** verify on the dev run (a) does the unused probe quote affect evaluation, (b) how a persona's yes records approval. Accept ADR-0008. `LeadSnapshot.from_api` must take permissions from run state before any outbound send.

## 2026-11-28 23:00

**Did:**
- `brain/codex.py`: `CodexClient` runs the local `codex` CLI on our ChatGPT subscription (isolated: no user config, read-only, temp dir, ephemeral). Strict-schema conversion, schema→prompt fallback, model fallback, timeout kill. ADR-0007.
- `LLM_PROVIDER=openai|codex` + `make_llm()`; with codex, the OpenRouter key (if set) is the fallback (`ChainLLM`). `llm_check.py` takes `codex:<model>` too.
- Live `LLM_PROVIDER=codex uv run python scripts/llm_check.py`: OK. Plain 2.8 s, JSON extraction 5.0 s (all fields right), voice turns p50 3.3 s. 153 tests.

**Next:** orchestrator + minimal brain + e-mail/WhatsApp, then a first `/testler` score.

**Blocked / need from teammate:** accept ADR-0004, 0006, 0007. Codex only runs where someone is logged in (`codex login`).

## 2026-11-28 22:30

**Did:**
- `api/client.py`: async `SandboxClient` for all 49 team endpoints. Bearer auth, retries with Retry-After (429/503/`IDEMPOTENCY_IN_PROGRESS`), deterministic `idem_key()`, pagination, local enum/limit validation, `-gzip` ETag fix. Checked against `openapi.json` (all aligned) and live (all 25 read endpoints, one lead PATCH test).
- `brain/llm.py`: OpenAI-compatible client (OpenRouter) with model fallback, JSON ladder, timeouts. `scripts/llm_check.py` benchmarks models. Picked `nemotron-3-ultra-550b:free` + 3 backups.
- `store/db.py`: SQLite store (ADR-0004): events dedupe + cursor, outbox, lead memory, transcript, api/llm/guard logs. `scripts/dump_state.py`.
- `policy/`: hybrid guard (ADR-0006). Code rules (consent, commerce, limits, prices in digits) + Jev classifier (`jev-1.14.0`, ~200–300 ms) + lexical fallback. Inbound = opt-out and manipulation only. A 21-message TR/EN sanity run through Jev caught every risky message, with extra labels on 7.
- 143 tests.

**Next:** orchestrator (events → memory → brain → guard → API); decide who detects the customer's "yes" (brain LLM or Jev).

**Blocked / need from teammate:**
- Accept or comment on ADR-0004 and ADR-0006 (both `Proposed`).
- OpenRouter free tier hit its **account-wide daily cap** (`429 free-models-per-day`). $10 credit raises it to 1,000/day. Needed before the brain can run.
- The dev run is shared: tell each other before a reset or evaluation.

**Learned about the API:** see `docs/challenge/api-notes.md` → Discovered behaviour (ETag `-gzip`, rate-limit bucket 60 refilling ~10/s, `event_type` field, our own PATCHes come back as `lead.updated` events, `/campaigns?at=`, campaign bounds in UTC).

## 2026-11-29 09:15

**Did:**
- `web/`: static demo site for the judges. Landing page (`index.html`: what the agent does, the pipeline and its five layers, grader results, setup, FAQ) and admin console (`admin.html`: overview charts, every lead's timeline of messages, extract output, engine decisions, guard verdicts and API actions, grader table). nginx `Dockerfile`, `/health`. See `web/README.md`.
- `scripts/export_dashboard.py`: exports one run from `data/agent.db` to `web/data/` (current generation only; logs are cut at the generation start). `--watch N` re-exports while a run is live; the console re-reads every 30 s.

**Next:** host it (Coolify, base dir `/web`, port 3000); make the repo public and add a LICENSE, or drop "open source" from the landing page; re-export after the final run.
