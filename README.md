# Global Connect: AI Sales Agent

Our entry for the **Global Connect · Diaspora AI Sales Challenge** (Girişimciler Company YC-month hackathon, Istanbul, 28–29 Nov 2026). It is an outbound AI sales agent that sells tickets for a fictional event to synthetic personas over AI↔AI voice, virtual WhatsApp and virtual e-mail. Everything goes through the organizers' sandbox API, and no real people are ever contacted.

- **Read first:** [`AGENTS.md`](AGENTS.md) (invariants, repo map, how we work)
- **Challenge facts:** [`docs/challenge/brief.md`](docs/challenge/brief.md)
- **Architecture:** [`docs/architecture/overview.md`](docs/architecture/overview.md)
- **All docs:** [`docs/README.md`](docs/README.md)

## Quickstart

```bash
uv sync
cp .env.example .env        # add SANDBOX_API_KEY, OPENAI_API_KEY (OpenRouter) and JEV_API_KEY
uv run python scripts/smoke.py       # sandbox key, run, run clock, leads (read-only)
uv run python scripts/llm_check.py   # LLM key + model latency
uv run python scripts/dump_state.py --pull   # local SQLite store contents
uv run pytest
```

## Layout

```
agent/     deployable agent (src/gc_agent, prompts, tests, Dockerfile)
evals/     committed eval evidence (reports/); the harness is `gc-agent --evaluate`
scripts/   dev utilities
docs/      challenge facts, architecture + ADRs, experiments, worklogs, submission
```

## Links

- Sandbox UI: https://hackathon.girisimciler.co/ (team login)
- API base: `https://hackathon.girisimciler.co/api/v1` · spec: `/api/v1/openapi.json` (snapshot in `docs/challenge/openapi.json`)
- Event page: https://girisimciler.co/eventstanbul/yc-hackathon
