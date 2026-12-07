# Web demo: landing page and admin console

A static, read-only site over one exported run. Nothing here talks to the sandbox API or holds a key.

| File | What it is |
|---|---|
| `index.html` | Landing page: the console, layers, the two model calls, the guard loop, the code layers, grader results, model cost against other models, speed and limits, setup, FAQ. Its numbers are written in by hand from `data/run.json` |
| `admin.html`, `admin.js`, `admin.css` | Console with a left sidebar. Monitor: Overview (run summary, funnel, how a message is handled, the rules checked), Leads (table → one page per lead: conversation across channels with the agent's reasoning before each reply, step-by-step trace, API calls, sales journey, what it learned and where, consent), Orders (each with the customer's yes), Activity log (every API write with its idempotency key). Safety: Consent, Guard rewrites (stopped draft beside what was sent). Quality: Reliability (retries, rate limits, failures and what happened next, limits under load, tests), Grader |
| `data/run.json`, `data/leads/*.json` | One run exported from `data/agent.db` by `scripts/export_dashboard.py` (synthetic sandbox data only). Only the 120 leads the run worked are exported; `totals.personas` keeps the sandbox's 1,000. `llm.cost` is the estimated model cost and its comparison with other models, `speed` the reply times |
| `assets/` | The design kit's CSS/JS the landing page uses (pruned to what it loads) |

## Refresh the data

```bash
uv run --with tiktoken python scripts/export_dashboard.py   # latest run in data/agent.db → web/data/ (tiktoken counts tokens exactly)
uv run python scripts/export_dashboard.py --watch 20   # keep re-exporting while a run is live
```

The console reads `data/run.json` once; reload the page after a re-export.

## Preview locally

```bash
cd web && python3 -m http.server 8000   # then open http://127.0.0.1:8000/ and /admin.html
```

`fetch` does not work from `file://`, so open it over http.

## Links

The console accepts `#overview`, `#leads`, `#lead/lead_014` (any lead id; `#lead_014` still works),
`#orders`, `#activity`, `#consent`, `#guard`, `#reliability`, `#grader`.

## Hosting

The site is served read-only from GitHub Pages at https://devfleksa.github.io/feda/
(console: https://devfleksa.github.io/feda/admin.html). `.github/workflows/pages.yml` publishes
this folder as is on every push to `main` that touches `web/`. There is no build step and no server.
