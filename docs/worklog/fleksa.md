# Worklog: fleksa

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
