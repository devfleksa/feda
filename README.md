# FEDA: AI sales agent for Global Connect

Our entry for the **Global Connect · Diaspora AI Sales Challenge** (Girişimciler Company YC-month hackathon, Istanbul, 28–29 Nov 2026). FEDA is an outbound AI sales agent. It sells tickets for a fictional event (Girişimciler Global Connect 2027) to synthetic diaspora personas over AI↔AI voice calls, virtual WhatsApp and virtual e-mail. Everything goes through the organizers' sandbox API, and no real person is ever contacted.

**Live demo:** https://feda.favci.com (landing page) · https://feda.favci.com/admin.html (console over the latest run: every lead, conversation, decision, guard verdict and order)

## Latest run (29 Nov 2026, dev run `02074f0b`, agent `v0.7-guard`)

The run was reset, then FEDA worked 120 of the sandbox's 1,000 personas (lead_001–lead_120, every scenario lead included) for 71 minutes, with 12 leads and 3 voice calls at a time.

| | |
|---|---|
| Leads reached | 119 of 120 (119 replied) |
| Quoted / booked | 111 quoted, **76 orders**, $13,954.80 (mock, nothing charged) |
| Orders by ticket | Community 42 · Student 16 · Founder 14 · Investor 4 |
| Channels | 117 voice calls (113 completed, 4 timed out) · 216 WhatsApp · 89 e-mail sent |
| Sends | 613: 602 passed the guard on the first draft, 11 after one rewrite, 0 fell back to a template |
| Opt-outs | 3 full + 12 single-channel revocations, **0 sends after a revocation** |
| Sandbox grader (`/dev/evaluate`) | 8 of 10 scenarios · **policy compliance 100% · quote accuracy 100% · 0 double orders · 0 consent violations** |

The two failed scenarios are known. `sc_07` (one order for lead_010) and `sc_08` (both languages for lead_014) depend on the scenario personas. The sandbox plays those only when we start the call with `--scenario-personas`, which this broad run did not use. Both passed on the 24-lead run that did (`evals/reports/evaluate-02074f0b-v0.6-engine.json`).

## How we made sure the data is accurate

- **The sandbox is the source of truth.** After the run we compared our export with `GET /runs/{id}/state`: 76 orders and $13,954.80 on both sides, at most one order per lead, and 117 calls on both sides. The score is the sandbox's own `/dev/evaluate` (`evals/reports/evaluate-02074f0b-v0.7-guard.json`), not our own.
- **A clean run.** The shared dev run was reset before the test, and the local store was wiped to a new generation. The export (`scripts/export_dashboard.py`) reads only that generation, so nothing from earlier versions is mixed in.
- **Prices are never generated.** Every amount in a message must match `/tickets`, a server quote for that lead, or the customer's own words. This is checked in code before every send.
- **One order per lead.** Every write uses a deterministic idempotency key that is reused on retry. An order needs a recorded "yes" to that exact quote, then quote → hold → confirm.
- **Consent before every contact.** Permissions are checked before each send or call, and an opt-out closes the channel at once. The grader counted 0 consent violations.
- **The guard was measured before the run** (`docs/experiments/EXP-003-jev-guard-false-alarms.md`). Every outbound text goes through code rules plus the Jev classifier. In the previous run all 42 Jev rejections were false alarms, so we:
  - rebuilt every logged guard decision as a test case (`scripts/guard_cases.py`);
  - hand-labelled them, plus 59 written TR/EN violations;
  - scored old against new with the real guard code against live Jev (`scripts/guard_eval.py`).

  Clean texts wrongly flagged went from 51/295 to 0/295, and on two held-out runs from 68/544 to 2/544. Real violations caught stayed at 44/45, and every opt-out was caught. In this run that meant 0 template fallbacks.
- **Limits were measured, not guessed.**
  - Codex throughput tops out at about 25 calls a minute no matter how many run in parallel. A lead needs about 11 model calls, so roughly 2 leads a minute, which sized the run at 120 leads.
  - The sandbox API allows 600 requests a minute; the run used about 56.
  - Jev answers in about 0.27 s. A model call costs about 0.027 Codex credits.

## Quickstart

```bash
uv sync
cp .env.example .env        # SANDBOX_API_KEY, JEV_API_KEY; LLM_PROVIDER=codex (or an OpenAI-compatible key)
uv run python scripts/smoke.py       # sandbox key, run, run clock, leads (read-only)
uv run pytest                        # 244 tests
uv run gc-agent --minutes 80 --idle-exit 180 --leads lead_001,…,lead_120 --max-llm 10 --max-calls 3 --evaluate
uv run python scripts/export_dashboard.py   # latest run → web/data/ for the console
```

More commands (trace report, extract replay, guard eval) are in [`AGENTS.md`](AGENTS.md).

## How it works

A code **orchestrator** polls `/events`, dedupes them and gives each lead one serial worker, with one memory shared across all three channels. A pure-code **sales engine** chooses the ticket and decides when to offer and when to commit. An LLM **brain** only reads the customer's message and writes the engine's moves as text. A **policy guard** (code rules and the Jev classifier) checks every action before it reaches the API. SQLite keeps an append-only log of events, decisions, guard verdicts and API calls, which is what the console shows. Details: [`docs/architecture/overview.md`](docs/architecture/overview.md) and the ADRs.

## Layout

```
agent/     deployable agent (src/gc_agent, prompts, tests)
web/       landing page + admin console (static, nginx), data exported from the latest run
evals/     eval evidence: /dev/evaluate reports, guard eval sets and reports
scripts/   dev utilities (smoke test, export, trace report, guard eval)
docs/      challenge facts, architecture + ADRs, experiments, worklogs
```

## Links

- Demo: https://feda.favci.com
- Sandbox UI: https://hackathon.girisimciler.co/ (team login)
- API base: `https://hackathon.girisimciler.co/api/v1` · spec: `/api/v1/openapi.json` (snapshot in `docs/challenge/openapi.json`)
- Event page: https://girisimciler.co/eventstanbul/yc-hackathon
