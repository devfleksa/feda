# Web demo: landing page and admin console

A static site for the judges, served by nginx. Nothing here talks to the sandbox API or holds a key.

| File | What it is |
|---|---|
| `index.html` | Landing page: what the agent does, its layers, grader results, setup, FAQ |
| `admin.html`, `admin.js`, `admin.css` | Console: overview, every lead's merged timeline (messages, what extract understood, engine decisions, guard verdicts, API actions), grader results |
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
health check path `/health`. No environment variables. Links: the console accepts `#overview`,
`#leads`, `#grader` and `#lead_014` (any lead id).

## Before it goes public

- The landing page calls FEDA open source and links `github.com/devfleksa/yc-hackathon`, which is
  private and has no LICENSE yet: make it public and add a license, or change the wording.
- `<link rel="canonical">` is commented out in `index.html` until the domain is known.
