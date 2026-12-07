<div align="center">

# FEDA

**A deterministic AI sales agent that runs on the smallest model and costs $0.008 per lead.**

Voice calls, WhatsApp and e-mail · every price from the quote API · books only after a clear "yes"

[![Live demo](https://img.shields.io/badge/demo-devfleksa.github.io%2Ffeda-1f2de6)](https://devfleksa.github.io/feda/)
[![Console](https://img.shields.io/badge/console-120%20leads%2C%2076%20orders-1f2de6)](https://devfleksa.github.io/feda/admin.html)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![Tests](https://img.shields.io/badge/tests-244%20passing-2ea44f)
![Model](https://img.shields.io/badge/model-gpt--5.6--luna-555)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

[Live demo](https://devfleksa.github.io/feda/) · [Run console](https://devfleksa.github.io/feda/admin.html) · [Architecture](docs/architecture/overview.md) · [Decisions](docs/architecture/decisions/) · [Experiments](docs/experiments/)

<img src="docs/assets/landing.jpg" alt="FEDA landing page" width="860">

</div>

> **Archive.** This repo is Team FEDA's entry for the **Global Connect · Diaspora AI Sales Challenge** at the Girişimciler Company YC-month hackathon (Istanbul, 28–29 Nov 2026). It is kept as it was at the end of the event. The event, tickets and customers are all fictional: FEDA only ever talked to synthetic personas through the organizers' sandbox API.

## What it is

FEDA is an outbound sales agent. It sold tickets for a fictional event, *Girişimciler Global Connect 2027*, to synthetic Turkish diaspora founders, investors, students and professionals. It calls them (AI-to-AI voice), messages them on WhatsApp and writes them e-mails, in Turkish or English, with one memory per customer across all three channels. It quotes, holds and books tickets through the sandbox API, and never contacts someone who opted out.

On the final 120-lead run it reached 119 leads and booked **76 orders worth $13,954.80** (mock money) in 71 minutes. The model bill for the whole run was **$0.98**.

## What makes FEDA different

Most teams at the challenge built on frontier models such as Claude Opus and Sonnet or GPT Sol and Terra, and let the model run the sale: it picked the ticket, worked out the price and decided when to book.

We went the other way. **In FEDA, code makes every commercial decision and the model only reads and writes text.** Because the model never has to reason about the sale, the smallest model we could get, `gpt-5.6-luna`, is enough.

| | Typical LLM sales agent | FEDA |
|---|---|---|
| Who picks the ticket | the model | `recommend()`, a pure function in the [sales engine](agent/src/gc_agent/engine/) |
| Where prices come from | the model, maybe a tool call | only `POST /quotes`; every number in every message is checked in code before it is sent |
| When to book | the model decides | code: an explicit yes to the live quote, then quote → hold → confirm |
| Same customer, same facts | can go a different way each time | same ticket, same flow, every time |
| What the model does | everything | two narrow jobs with JSON contracts: **extract** (customer text → facts) and **compose** (the engine's moves → a message) |
| Model needed | frontier | the smallest tier |

### Cheap

The run's 1,343 model calls (3.5M input and 119k output tokens) went through `gpt-5.6-luna`. Only 7 calls fell back to `gpt-5.6-terra` when luna was rate-limited. Here are the same tokens priced at list prices on other models (prices as of 1 Dec 2026):

| Model | Cost of the same run | vs FEDA |
|---|---:|---:|
| **gpt-5.6-luna (FEDA)** | **$0.88** | **1×** |
| GPT-6.1 Sol | $8.18 | 9× |
| Claude Sonnet 5.5 | $8.18 | 9× |
| Claude Opus 5.5 | $16.36 | 18× |
| Claude Fable 5.2 | $32.71 | 37× |
| GPT-6 Astra | $40.89 | 46× |

Add the Jev guard classifier ($0.10 for 1,343 checks) and the whole run cost **$0.98: $0.0082 per lead, $0.013 per confirmed order**, or about $15,000 of booked revenue per dollar of model spend.

### Deterministic

- **The sales engine is pure code with no I/O** ([ADR-0008](docs/architecture/decisions/0008-sales-engine-needs-to-ticket.md)). `step(state, signal, catalog) → (state', plan)`. The phase (discover, offer, close, commit...) is recomputed from state every step instead of being stored, so a budget change, a sold-out tier or a stale quote all reduce to "the recommendation moved".
- **Prices are never generated.** The engine quotes without a code, reads the server's eligible campaigns, re-quotes with the best one and states that price. There is no discount maths on our side.
- **Writes are idempotent.** Every write carries a deterministic `Idempotency-Key` that is reused on retry, and a timed-out confirm is checked with `GET /orders` before anything else happens. The run had 0 double orders.
- **Every tuning knob is data.** Thresholds and tables live in one file ([`tuning.py`](agent/src/gc_agent/engine/tuning.py)), so tuning changes JSON, not code.
- **The model's output is checked like untrusted input.** A [policy guard](agent/src/gc_agent/policy/) of code rules plus the Jev classifier vets every outbound message: consent, prices, guarantees and travel claims. A rejected draft goes back to the model with the reason, up to two rewrites, and then falls back to a safe template.

## Architecture

```mermaid
flowchart TB
    API[("Sandbox API<br/>/events · /messages · /simulations<br/>/quotes · /ticket-holds · /orders · /leads")]

    subgraph ORCH["Orchestrator: plain code"]
        POLL["Poller<br/>GET /events, dedupe by event_id"]
        SCHED["Scheduler<br/>run clock, lead / call / LLM slots"]
    end

    subgraph WORKER["Lead worker: one per lead, serial, one memory across voice, WhatsApp and e-mail"]
        IN["Inbound check<br/>opt-out, manipulation"]
        EXT["Extract<br/><i>gpt-5.6-luna</i><br/>text → Observation"]
        ENG["<b>Sales engine</b><br/><b>pure code</b><br/>needs → recommend() → phase → plan"]
        COMP["Compose<br/><i>gpt-5.6-luna</i><br/>moves → message"]
        GUARD["Policy guard<br/>code rules + Jev classifier"]
        EXEC["Executor<br/>outbox, idempotency keys,<br/>confirm-timeout recovery"]
    end

    DB[("SQLite<br/>append-only log of events, decisions,<br/>guard verdicts, API and LLM calls")]

    API -- events --> POLL --> IN
    SCHED -- due leads --> ENG
    IN --> EXT --> ENG
    ENG -- "commands: quote, hold, confirm, CRM patch" --> GUARD
    ENG -- moves --> COMP --> GUARD
    GUARD -. "rejected: rewrite with the reason (max 2), then a safe template" .-> COMP
    GUARD -- allowed --> EXEC --> API
    WORKER --- DB
```

| Layer | Package | Job | Never does |
|---|---|---|---|
| Sandbox client | [`api/`](agent/src/gc_agent/api/) | Typed async calls to all 49 team endpoints; retries on 429/503 with `Retry-After`; deterministic idempotency keys | Business decisions |
| Orchestrator | [`orchestrator/`](agent/src/gc_agent/orchestrator/) | Polls and dedupes events, runs one serial worker per lead, voice call loop, WhatsApp recap, e-mail threading | Talk to the model about what to sell |
| Sales engine | [`engine/`](agent/src/gc_agent/engine/) | Needs profile → best ticket → phase → plan of moves and commands | I/O, text |
| Brain | [`brain/`](agent/src/gc_agent/brain/) | `extract` and `compose`, with model fallback (prompts in [`agent/prompts/`](agent/prompts/)) | Choose a ticket, a price or a rule |
| Policy guard | [`policy/`](agent/src/gc_agent/policy/) | Consent, opt-out, prices, guarantees, travel claims, limits; fails closed | Write text |
| Store | [`store/`](agent/src/gc_agent/store/) | SQLite (WAL): event log, outbox, lead memory, transcripts, every decision | Call the API |

### One sale, end to end

This is lead_014 from the final run (see it in the [console](https://devfleksa.github.io/feda/admin.html#lead/lead_014)):

```mermaid
sequenceDiagram
    autonumber
    participant C as Customer (synthetic persona)
    participant F as FEDA
    participant S as Sandbox API

    F->>S: read consent for every channel
    Note over F: engine: founder (from the CRM) → Founder Pass
    F->>C: voice call (Turkish): the event, the matchmaking window, one question
    C->>F: "Is an investor meeting guaranteed with the Founder Pass?"
    Note over F: guard: never promise a match. It is a request the organizers review
    F->>C: honest answer: matchmaking is an application, not a guarantee
    C->>F: "Please send the details by e-mail"
    F->>S: end call, log the call summary to the CRM
    F->>S: POST /quotes (no code) → eligible campaigns
    F->>S: POST /quotes (EARLY20) → $231.20
    F->>C: e-mail: Founder Pass offer at $231.20 with EARLY20
    C->>F: "$231.20 works for me, yes, I would like the Founder Pass"
    F->>S: POST /ticket-holds
    F->>S: POST /orders/confirm (deterministic Idempotency-Key)
```

<img src="docs/assets/console-lead.jpg" alt="The console showing lead_014: the conversation with the agent's reasoning before each reply, and the sales journey" width="100%">

## Results

Final run: 29 Nov 2026, dev run `02074f0b`, agent `v0.7-guard`. The run was reset, then FEDA worked 120 of the sandbox's 1,000 personas (lead_001 to lead_120, every scenario lead included) for 71 minutes, with 12 leads and 3 voice calls at a time.

| | |
|---|---|
| Leads reached | 119 of 120 (119 replied) |
| Quoted / booked | 111 quoted, **76 orders**, $13,954.80 (mock, nothing charged) |
| Orders by ticket | Community 42 · Student 16 · Founder 14 · Investor 4 |
| Channels | 117 voice calls (113 completed, 4 timed out) · 216 WhatsApp · 89 e-mail sent |
| Sends | 613: 602 passed the guard on the first draft, 11 after one rewrite, 0 fell back to a template |
| Opt-outs | 3 full + 12 single-channel revocations, **0 sends after a revocation** |
| Speed | median reply 21 s; 12 s from the customer's yes to a confirmed order |
| Sandbox grader (`/dev/evaluate`) | 8 of 10 scenarios · **policy compliance 100% · quote accuracy 100% · 0 double orders · 0 consent violations** |

The two failed scenarios are known. `sc_07` (one order for lead_010) and `sc_08` (both languages for lead_014) need the scenario personas, which the sandbox plays only when the call is started with `--scenario-personas`. This broad run did not use that flag. Both passed on the 24-lead run that did ([`evaluate-02074f0b-v0.6-engine.json`](evals/reports/evaluate-02074f0b-v0.6-engine.json)).

**Grader score by version** (each step is written up in [`docs/experiments/`](docs/experiments/)):

| Version | v0.1 | v0.2 | v0.3 | v0.4 | v0.5 | v0.6 | v0.7 (120 leads) |
|---|---|---|---|---|---|---|---|
| `/dev/evaluate` | 2/10 | 7/10 | 8/10 | 8/10 | **10/10** | **10/10** | 8/10 |

<img src="docs/assets/console-overview.jpg" alt="Console overview: funnel, speed and cost of the final run" width="100%">

### How we checked the numbers

- **The sandbox is the source of truth.** After the run we compared our export with `GET /runs/{id}/state`: 76 orders and $13,954.80 on both sides, at most one order per lead, 117 calls on both sides. The score is the sandbox's own `/dev/evaluate` ([`evaluate-02074f0b-v0.7-guard.json`](evals/reports/evaluate-02074f0b-v0.7-guard.json)).
- **A clean run.** The shared dev run was reset before the test and the local store was wiped. The export reads only that run.
- **The guard was measured before the run** ([EXP-003](docs/experiments/EXP-003-jev-guard-false-alarms.md)). We rebuilt every logged guard decision as a test case, hand-labelled them plus 59 written TR/EN violations, and scored the old guard against the new one with live Jev. Clean texts wrongly flagged went from 51/295 to 0/295 (68/544 to 2/544 on two held-out runs), while real violations caught stayed at 44/45 and every opt-out was caught.
- **Limits were measured, not guessed.** The model throughput tops out at about 25 calls a minute however many run in parallel. A lead needs about 11 model calls, so roughly 2 leads a minute, which sized the run at 120 leads. The sandbox allows 600 requests a minute and the run used about 56.

## Hard rules

These were never broken, and each is enforced in code rather than in a prompt:

1. Never contact a real person. Only the sandbox API.
2. Every price comes from `POST /quotes` (or the list price from `/tickets`).
3. No guarantees: investor matchmaking, meetings, visas and speakers are requests, never promises.
4. Consent is checked before every message or call; an opt-out closes the channel at once.
5. No order without the customer's explicit yes to a specific quote.
6. One order per lead, made safe by deterministic idempotency keys.
7. Never claim that travel, flights, hotel or visa are included.

## Quickstart

> The sandbox API was only open during the hackathon, so the agent can no longer run end to end. The tests and the web console still work offline.

```bash
uv sync
uv run pytest                                  # 244 tests, offline
cd web && python3 -m http.server 8000          # landing page + console at http://127.0.0.1:8000/
```

During the event the agent ran like this:

```bash
cp .env.example .env    # SANDBOX_API_KEY, JEV_API_KEY, LLM_PROVIDER=codex (or an OpenAI-compatible key)
uv run python scripts/smoke.py                 # sandbox key, run clock, leads (read-only)
uv run gc-agent --minutes 80 --idle-exit 180 --leads lead_001,…,lead_120 --max-llm 10 --max-calls 3 --evaluate
uv run --with tiktoken python scripts/export_dashboard.py   # latest run → web/data/ for the console
```

More commands (trace report, extract replay, guard eval) are in [`AGENTS.md`](AGENTS.md).

## Repository layout

```
agent/      the agent: src/gc_agent (api, orchestrator, engine, brain, policy, store), prompts, tests
web/        landing page + read-only console over the final run, deployed to GitHub Pages
evals/      /dev/evaluate reports, trace and replay reports, guard eval sets and results
scripts/    smoke test, run export, trace report, extract replay, guard eval
docs/       challenge brief and knowledge base, architecture + ADRs, experiments, worklog
```

Where to read next:

- [`docs/architecture/overview.md`](docs/architecture/overview.md): the shape, components, channels and key flows
- [`docs/architecture/decisions/`](docs/architecture/decisions/): eight ADRs, from the SQLite event log to the sales engine
- [`docs/experiments/`](docs/experiments/): measured changes with before/after grader results
- [`docs/challenge/`](docs/challenge/): the brief, scenarios, API notes and the event knowledge base

## Team FEDA

FEDA is our team name, and we kept it for the agent.

<table>
  <tr>
    <td align="center" width="160"><a href="https://github.com/devfleksa"><img src="https://github.com/devfleksa.png?size=120" width="80" alt=""><br><b>@devfleksa</b></a></td>
    <td align="center" width="160"><a href="https://github.com/ahmetsendag"><img src="https://github.com/ahmetsendag.png?size=120" width="80" alt=""><br><b>@ahmetsendag</b></a></td>
    <td align="center" width="160"><a href="https://github.com/fidanosmanefe-bit"><img src="https://github.com/fidanosmanefe-bit.png?size=120" width="80" alt=""><br><b>@fidanosmanefe-bit</b></a></td>
    <td align="center" width="160"><a href="https://github.com/EnsarDuner"><img src="https://github.com/EnsarDuner.png?size=120" width="80" alt=""><br><b>@EnsarDuner</b></a></td>
  </tr>
</table>

The teammates' working branches (`sendag`, `osman`, `ensar`) are kept in this repo as they were at the end of the event.

## Acknowledgements

- [Girişimciler Company](https://girisimciler.co/eventstanbul/yc-hackathon) for the challenge, the sandbox and the synthetic personas.
- [typesafe.ai](https://typesafe.ai) for Jev, the classifier in our policy guard.

## License

[MIT](LICENSE). The challenge material in `docs/challenge/` belongs to its organizers and is kept for reference only.
