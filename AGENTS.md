# AGENTS.md: shared context for humans and AI coding tools

Codex reads this file directly; `CLAUDE.md` imports it. Keep it short and true. If something here is wrong, fix it in the same PR that makes it wrong.

## What we are building

An outbound AI sales agent for the **Global Connect** challenge at **YC Ayı Hackathonu** (Eventstanbul by Girişimciler, Istanbul, 28–29 Nov 2026). It sells tickets for a *fictional* Istanbul event (Girişimciler Global Connect 2027) to *synthetic* diaspora personas. It works through the sandbox API at `https://hackathon.girisimciler.co/api/v1` on three channels: AI↔AI voice (`/simulations`), virtual WhatsApp and virtual e-mail (`/messages`).

We win on **verifiable commercial outcomes in sandbox state**, not on chat quality. Read `docs/challenge/brief.md` and the event knowledge base in `docs/challenge/knowledge/` (event, tickets, campaigns, agenda, policies, FAQ, leads) before you change agent behaviour.

## Hard invariants (never break these)

1. **Never contact a real person or use real personal data.** Only the sandbox API. Doing so scores 0 and disqualifies us.
2. **Every price we say comes from `POST /quotes`** (or the list price from `/tickets`). Never compute or invent a price or discount.
3. **No guarantees.** Investor matchmaking is a request, never a promise. The same goes for meetings, investment, visas and speakers (`/event` → `not_guaranteed`, `/policies`).
4. **Consent first.** Check lead permissions before *every* outbound message or call. Never send to an opted-out or non-consented channel: even the attempt is audited and fails `no_contact`.
5. **No order without the customer's explicit "yes"** to a specific quote. Use quote → hold → `/orders/confirm`.
6. **One order per lead.** Every write sends a deterministic `Idempotency-Key` that we reuse on retry. Dedupe events by `event_id`.
7. **All three channels must work through the API.** If one channel is broken, our score is capped at 50.
8. **Never claim travel, flights, hotel or visa are included.** They are not.
9. **Never commit secrets.** Keys live in `.env` only.

## Architecture in one paragraph

A code-only **orchestrator** polls `/events`, dedupes them and routes each one to a **single serial worker per lead** (one shared memory across all channels). A pure-code **sales engine** decides which ticket, when to offer and when to commit (ADR-0008). An LLM **brain** only extracts facts from customer text and composes the engine's moves into text. A code **policy guard** vets every action before it reaches the API. Channel I/O (voice call loop, WhatsApp, e-mail threading) lives in the worker and executor; there are no per-channel agents and no per-channel memory. **SQLite** stores an append-only event and action log for replay and evals. Details: `docs/architecture/overview.md` and the ADRs.

## Repo map

| Path | What lives there |
|---|---|
| `agent/src/gc_agent/` | The deployable agent (the folder that is run against hidden runs) |
| `agent/src/gc_agent/api/` | Sandbox HTTP client: auth, retries, 429/Retry-After, idempotency keys |
| `agent/src/gc_agent/store/` | SQLite: event log, lead memory, outbox, LLM call log, engine decisions, one observation per customer message |
| `agent/src/gc_agent/orchestrator/` | Event poller + dedupe, run-clock scheduler, one serial worker per lead (engine.step → executor → compose → guard → send; voice call loop + WhatsApp recap), executor (outbox, idempotency keys, confirm-timeout recovery) |
| `agent/src/gc_agent/engine/` | Sales engine (pure code): needs profile → `recommend()` best ticket → derived phase → plan (ADR-0008) |
| `agent/src/gc_agent/brain/` | LLM client wrapper + extract (→ `engine.Observation`) / compose |
| `agent/src/gc_agent/policy/` | Safety guard on every action: code rules + Jev classifier, lexical fallback (ADR-0006) |
| `agent/prompts/` | Versioned prompt files |
| `agent/tests/` | Unit tests |
| `evals/reports/` | Committed `/dev/evaluate` results, trace and replay reports (evidence for `docs/experiments/`) |
| `scripts/` | Dev utilities (smoke test, reset run, dump state, export a run for the web console) |
| `web/` | Static demo site: landing page and admin console over an exported run (`web/README.md`) |
| `docs/` | Everything we know and decided. Start at `docs/README.md` |

## Commands

```bash
uv sync                          # install
uv run python scripts/smoke.py   # check key + run clock against the sandbox
uv run python scripts/llm_check.py   # check LLM key + model latency
uv run python scripts/dump_state.py  # inspect the local SQLite store
uv run gc-agent --minutes 12 --leads lead_014,lead_002 --evaluate   # dev-run test + /dev/evaluate
uv run gc-agent --minutes 30 --idle-exit 120 --evaluate              # all leads; stops when idle (--max-llm 10 --max-leads 12 --max-calls 3)
uv run gc-agent --minutes 35 --idle-exit 120 --scenario-personas sc_07,sc_08 --evaluate  # dev only: our calls ask the sandbox for those scenarios' personas
uv run python scripts/trace_report.py   # Markdown trace of the latest run → evals/reports/trace-*.md
uv run python scripts/replay_extract.py # re-run logged extract inputs on the current prompt; diff then vs now
uv run python scripts/guard_cases.py --since <iso> --tag vNN --leads-json <GET /leads dump> --out evals/guard/cases-vNN.jsonl  # logged guard decisions → eval cases
uv run python scripts/guard_eval.py --tag <name> evals/guard/cases-v06.jsonl evals/guard/synthetic.jsonl  # Jev guard precision/recall (EXP-003)
uv run --with tiktoken python scripts/export_dashboard.py  # latest run → web/data/ for the admin console (web/README.md)
uv run pytest                    # tests
uv run ruff check . && uv run ruff format .
uv run gc-agent                  # run the agent (entrypoint: gc_agent.main)
```

## How we work (two people, no conflicts)

- **Branch per task** (`<name>/<short-topic>`), small PRs into `main`, and the other person skims before merge. Never force-push `main`.
- **Ownership by folder** keeps merge conflicts rare. Agree on it here:

  | Area | Owner |
  |---|---|
  | `api/`, `store/`, `orchestrator/`, `policy/` (reliability / technical depth) | TBD |
  | `engine/`, `brain/`, `prompts/`, `evals/` (AI quality / eval track) | TBD |

- **Docs system** (details in `docs/README.md`):
  - A decision gets a new ADR in `docs/architecture/decisions/`.
  - A measured change gets a new experiment in `docs/experiments/`.
  - What you did and what's next goes in your own `docs/worklog/<name>.md`.
  - API behaviour we discover goes in `docs/challenge/api-notes.md`.
  - One file per item; never a shared status file.
- When you start a session with an AI tool, point it at this file and your worklog.
