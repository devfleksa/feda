# Web demo: landing page and admin console

A static site for the judges, served by nginx. Nothing here talks to the sandbox API or holds a key.

| File | What it is |
|---|---|
| `index.html` | Landing page: the console, layers, the two model calls, the guard loop, the code layers, grader results, costs and limits, setup, FAQ. Its numbers are written in by hand: update them after a broader run |
| `admin.html`, `admin.js`, `admin.css` | Console with a left sidebar. Monitor: Overview (run summary, funnel, how a message is handled, the rules checked), Leads (table → one page per lead: conversation across channels with the agent's reasoning before each reply, step-by-step trace, API calls, sales journey, what it learned and where, consent), Orders (each with the customer's yes), Activity log (every API write with its idempotency key). Safety: Consent, Guard rewrites (stopped draft beside what was sent). Quality: Reliability (retries, rate limits, failures and what happened next, limits under load, tests), Grader |
| `data/run.json`, `data/leads/*.json` | One run exported from `data/agent.db` by `scripts/export_dashboard.py` (synthetic sandbox data only) |
| `assets/` | The design kit's CSS/JS the landing page uses (pruned to what it loads) |
| `Dockerfile`, `nginx.conf` | nginx on port 3000, `/health` for the health check |

## Refresh the data

```bash
uv run python scripts/export_dashboard.py              # latest run in data/agent.db → web/data/
uv run python scripts/export_dashboard.py --watch 20   # keep re-exporting while a run is live
```

The console re-reads `data/run.json` every 30 s, so a re-export shows up without a reload. To update
the hosted site, commit `web/data/` and push (auto-deploy rebuilds the image).

## Preview locally

```bash
cd web && python3 -m http.server 8000   # then open http://127.0.0.1:8000/ and /admin.html
```

`fetch` does not work from `file://`, so open it over http.

## Deploy (Coolify)

Application from this repo, Dockerfile build pack, **Base Directory** `/web`, **Ports Exposes** `3000`,
health check path `/health`. No environment variables. Live at https://feda.favci.com (hk-main). Links: the console accepts `#overview`,
`#leads`, `#lead/lead_014` (any lead id; `#lead_014` still works), `#orders`, `#activity`, `#consent`, `#guard`, `#reliability`, `#grader`.

## Before it goes public

- The landing page calls FEDA open source and links `github.com/devfleksa/yc-hackathon`, which is
  private and has no LICENSE yet: make it public and add a license, or change the wording.
