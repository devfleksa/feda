# ruff: noqa: E501  (summary dicts read better unwrapped)
"""Export one agent run from the local SQLite store as JSON for the web admin page.

The admin page (web/admin.html) is static: it reads what this script writes.

    uv run python scripts/export_dashboard.py                 # latest run → web/data/
    uv run python scripts/export_dashboard.py --run <run_id>  # a given run
    uv run python scripts/export_dashboard.py --watch 20      # re-export every 20 s while a run is live

Output:
    web/data/run.json             overview, funnel, eval results, one summary row per lead
    web/data/leads/<lead_id>.json one lead's merged timeline: messages, what extract understood,
                                  each engine decision, guard verdicts and API actions

Only synthetic sandbox data is exported (personas, sandbox ids). Full LLM prompts are left
out: they are large and the decisions, observations and guard verdicts already show the
reasoning. No keys or headers are stored in the database to begin with.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "agent.db"
DEFAULT_OUT = ROOT / "web" / "data"
SEED_LEADS = ROOT / "docs" / "challenge" / "knowledge" / "raw" / "leads.json"
EVAL_DIR = ROOT / "evals" / "reports"

SEGMENTS = {
    "Kurucu": "founder",
    "Yatırımcı": "investor",
    "Öğrenci": "student",
    "Operatör": "operator",
}
COUNTRIES = {
    "ABD": "US",
    "Almanya": "DE",
    "İsviçre": "CH",
    "Hollanda": "NL",
    "Birleşik Krallık": "GB",
    "Fransa": "FR",
    "Kanada": "CA",
    "İsveç": "SE",
    "Avustralya": "AU",
    "BAE": "AE",
}
TIER_NAMES = {
    "pass_founder": "Founder Pass",
    "pass_investor": "Investor Pass",
    "pass_student": "Student Pass",
    "pass_community": "Community Pass",
}
# Actions shown on a lead's timeline; message and voice sends are already shown as turns.
TIMELINE_ACTIONS = {
    "create_quote",
    "create_hold",
    "confirm_order",
    "patch_lead",
    "log_activity",
    "request_eligibility",
    "request_matchmaking",
    "start_call",
    "end_call",
}


# API list prices in USD per 1M tokens (input, output), checked 2026-12-01. The run used the
# Codex CLI on a ChatGPT plan, which reports no usage, so the cost is estimated: tokens counted
# from the logged prompts and outputs, priced at the model's API list price with no cache
# discount. Hidden reasoning tokens (the run used low effort) are not in the logs.
PRICES_AS_OF = "2026-12-01"
RUN_PRICES = {
    "gpt-5.6-luna": (0.20, 1.20),
    "gpt-5.6-terra": (2.00, 12.00),
}
# The same token volume priced on other leading models, for comparison.
COMPARE_PRICES = [
    ("GPT-6.1 Sol", "OpenAI", 2.00, 10.00),
    ("Claude Sonnet 5.5", "Anthropic", 2.00, 10.00),
    ("Claude Opus 5.5", "Anthropic", 4.00, 20.00),
    ("Claude Fable 5.2", "Anthropic", 8.00, 40.00),
    ("GPT-6 Astra", "OpenAI", 10.00, 50.00),
]


# Jev (TypeSafe's classifier, the guard's Layer 2) bills input tokens only: $0.042 per 1M, output
# free. The run did not log Jev's usage, so each call is priced at the mean request size measured
# by rebuilding the guard's own request bodies for evals/guard/cases-v06.jsonl (tiktoken o200k_base).
JEV_PRICE_IN = 0.042
JEV_TOKENS_PER_CALL = {"inbound": 1368, "outbound": 2212}


def jev_cost(guards: list, n_leads: int) -> dict:
    calls = Counter(
        "inbound" if g["decision"] == "inbound" else "outbound"
        for g in guards
        if g["classifier"] == "jev"
    )
    tokens = sum(n * JEV_TOKENS_PER_CALL[d] for d, n in calls.items())
    usd = round(tokens * JEV_PRICE_IN / 1e6, 4)
    lat = sorted(g["latency_ms"] for g in guards if g["classifier"] == "jev" and g["latency_ms"])
    return {
        "calls": sum(calls.values()),
        "by_direction": dict(calls),
        "input_tokens": tokens,
        "usd": usd,
        "per_lead_usd": round(usd / n_leads, 5) if n_leads else None,
        "p50_ms": round(lat[len(lat) // 2]) if lat else None,
        "price_in_per_m": JEV_PRICE_IN,
        "method": "mean request size rebuilt from evals/guard/cases-v06.jsonl",
    }


def token_counter():
    """tiktoken's o200k_base when installed (`uv run --with tiktoken ...`), else ~3.8 chars a token."""
    try:
        import tiktoken

        enc = tiktoken.get_encoding("o200k_base")
        return (lambda s: len(enc.encode(s))), "tiktoken o200k_base"
    except Exception:  # noqa: BLE001
        return (lambda s: round(len(s) / 3.8)), "characters / 3.8"


def llm_cost(llm: list, n_leads: int, n_orders: int, revenue: float) -> dict:
    count, method = token_counter()
    by_model: dict[str, dict] = {}
    for r in llm:
        name = (r["model"] or "").split(":")[-1]
        m = by_model.setdefault(name, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        m["calls"] += 1
        m["input_tokens"] += r["prompt_tokens"] or count(f"{r['system'] or ''}\n{r['user'] or ''}")
        m["output_tokens"] += r["completion_tokens"] or count(r["output"] or "")
    tin = sum(m["input_tokens"] for m in by_model.values())
    tout = sum(m["output_tokens"] for m in by_model.values())
    for name, m in by_model.items():
        pin, pout = RUN_PRICES.get(name, (0.0, 0.0))
        m["usd"] = round((m["input_tokens"] * pin + m["output_tokens"] * pout) / 1e6, 4)
    usd = round(sum(m["usd"] for m in by_model.values()), 4)
    return {
        "usd": usd,
        "input_tokens": tin,
        "output_tokens": tout,
        "per_lead_usd": round(usd / n_leads, 5) if n_leads else None,
        "per_order_usd": round(usd / n_orders, 5) if n_orders else None,
        "revenue_per_usd": round(revenue / usd) if usd else None,
        "by_model": by_model,
        "compare": [
            {
                "model": name,
                "provider": prov,
                "in": pin,
                "out": pout,
                "usd": round((tin * pin + tout * pout) / 1e6, 2),
            }
            for name, prov, pin, pout in COMPARE_PRICES
        ],
        "method": method,
        "prices_as_of": PRICES_AS_OF,
    }


def reply_speed(timelines: dict[str, list[dict]]) -> dict:
    """Seconds from a customer message to the agent's next message on the same channel."""
    from statistics import median

    gaps: dict[str, list[float]] = defaultdict(list)
    for items in timelines.values():
        msgs = [x for x in items if x["type"] == "message"]
        for i, x in enumerate(msgs):
            if x["dir"] != "inbound":
                continue
            nxt = next((y for y in msgs[i + 1 :] if y["dir"] == "outbound"), None)
            if not nxt or nxt["channel"] != x["channel"]:
                continue
            g = (iso(nxt["t"]) - iso(x["t"])).total_seconds()
            if 0 <= g < 600:  # a longer gap is a follow-up, not a reply
                gaps[x["channel"]].append(g)
    every = [g for v in gaps.values() for g in v]
    return {
        "replies": len(every),
        "median_s": round(median(every), 1) if every else None,
        "by_channel": {ch: round(median(v), 1) for ch, v in sorted(gaps.items())},
    }


def yes_to_order(orders: list[dict]) -> float | None:
    """Median seconds from the customer's yes to the confirmed order."""
    from statistics import median

    gaps = [
        (iso(o["ordered_at"]) - iso(o["yes_at"])).total_seconds()
        for o in orders
        if o.get("yes_at") and o.get("ordered_at")
    ]
    return round(median(gaps), 1) if gaps else None


def iso(t: str) -> datetime:
    return datetime.fromisoformat(t.replace("Z", "+00:00"))


def j(s: str | None):
    if not s:
        return None
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return None


def rows(db: sqlite3.Connection, sql: str, *args) -> list[sqlite3.Row]:
    return db.execute(sql, args).fetchall()


def latest_run(db: sqlite3.Connection) -> str:
    r = db.execute(
        "SELECT run_id FROM turns GROUP BY run_id ORDER BY MAX(occurred_at) DESC LIMIT 1"
    ).fetchone()
    if not r:
        r = db.execute(
            "SELECT run_id FROM actions GROUP BY run_id ORDER BY MAX(created_at) DESC LIMIT 1"
        ).fetchone()
    if not r:
        raise SystemExit("no run in the store")
    return r[0]


def generation_start(db: sqlite3.Connection, run: str) -> str:
    """Lead memory, turns, outbox and events are reset per generation; logs are kept.

    The earliest row of the reset tables marks where the current generation began, so the
    logs are cut there and the page shows one consistent run."""
    marks = [
        db.execute("SELECT MIN(created_at) FROM actions WHERE run_id=?", (run,)).fetchone()[0],
        db.execute("SELECT MIN(occurred_at) FROM turns WHERE run_id=?", (run,)).fetchone()[0],
        db.execute("SELECT MIN(received_at) FROM events WHERE run_id=?", (run,)).fetchone()[0],
    ]
    marks = [m for m in marks if m]
    if not marks:
        return "0000"
    # a few seconds of slack: the first decision is logged just before its first action
    t = datetime.fromisoformat(min(marks).replace("Z", "+00:00")).timestamp() - 5
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def money(v) -> float | None:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def seed_profiles() -> dict[str, dict]:
    if not SEED_LEADS.exists():
        return {}
    out = {}
    for r in json.loads(SEED_LEADS.read_text()):
        loc = r.get("location") or ""
        for tr, en in COUNTRIES.items():
            loc = loc.replace(tr, en)
        out[r["id"]] = {
            "name": r.get("name"),
            "city": loc,
            "segment": SEGMENTS.get(r.get("segment"), (r.get("segment") or "").lower()),
            "budget": r.get("budget"),
        }
    return out


def summarize_action(kind: str, req: dict, resp: dict) -> dict:
    req, resp = req or {}, resp or {}
    if kind == "create_quote":
        return {
            "tier": resp.get("tier_id") or req.get("tier_id"),
            "code": resp.get("campaign_code") or req.get("campaign_code"),
            "base": money(resp.get("base_price_usd")),
            "discount": money(resp.get("discount_usd")),
            "price": money(resp.get("final_price_usd")),
            "quote_id": resp.get("quote_id"),
            "eligible": [c.get("code") for c in resp.get("eligible_campaigns") or []],
        }
    if kind == "create_hold":
        return {
            "hold_id": resp.get("hold_id"),
            "quote_id": req.get("quote_id"),
            "expires_at": resp.get("expires_at"),
            "left": resp.get("availability_after"),
        }
    if kind == "confirm_order":
        return {
            "order_id": resp.get("order_id"),
            "tier": resp.get("tier_id"),
            "price": money(resp.get("amount_usd")),
            "state": resp.get("state"),
            "payment": resp.get("payment_status"),
            "approval_id": resp.get("approval_id"),
        }
    if kind == "patch_lead":
        return {"fields": req.get("fields") or {}}
    if kind == "log_activity":
        return {"activity": req.get("type"), "summary": req.get("summary")}
    if kind in ("request_eligibility", "request_matchmaking"):
        return {
            "tier": req.get("tier_id"),
            "state": resp.get("state"),
            "id": resp.get("request_id"),
        }
    if kind == "start_call":
        return {
            "simulation_id": resp.get("simulation_id"),
            "persona": resp.get("persona_id"),
            "scenario": resp.get("scenario_id"),
        }
    if kind == "end_call":
        summ = resp.get("summary") or {}
        return {
            "simulation_id": req.get("simulation_id"),
            "disposition": req.get("disposition"),
            "summary": summ.get("text") if isinstance(summ, dict) else summ,
        }
    return {}


def compact_obs(o: dict | None) -> dict:
    """Keep only what extract actually found, so the page shows signal, not empty slots."""
    if not o:
        return {}
    keep = {}
    for k, v in o.items():
        if v in (None, False, [], {}, ""):
            continue
        keep[k] = v
    return keep


def guard_item(r: sqlite3.Row) -> dict:
    d = j(r["detail"]) or {}
    scores = d.get("scores") or {}
    top = sorted(scores.items(), key=lambda kv: -kv[1])[:3]
    return {
        "decision": r["decision"],
        "action": r["action_kind"],
        "classifier": r["classifier"],
        "degraded": bool(r["degraded"]),
        "latency_ms": round(r["latency_ms"] or 0),
        "violations": [
            {"rule": v.get("rule"), "message": v.get("message"), "source": v.get("source")}
            for v in d.get("violations") or []
        ],
        "scores": {k: round(v, 2) for k, v in top},
        "rules_run": len(d.get("rules_run") or []),
        "opt_out": d.get("opt_out"),
        "manipulation": d.get("manipulation"),
        "fallback": d.get("fallback"),
        "text": r["text"],
    }


def latest_eval(run: str, version: str | None) -> dict | None:
    files = sorted(EVAL_DIR.glob(f"evaluate-{run[:8]}-*.json"), key=lambda p: p.stat().st_mtime)
    if version:
        exact = [p for p in files if p.stem.endswith(version)]
        files = exact or files
    if not files:
        return None
    d = json.loads(files[-1].read_text())
    return {
        "agent_version": d.get("agent_version"),
        "evaluated_at": d.get("evaluated_at"),
        "results": [
            {
                "scenario": r.get("scenario_id"),
                "lead_id": r.get("lead_id"),
                "assertion": r.get("assertion"),
                "dimension": r.get("dimension"),
                "pass": r.get("pass"),
                "score": r.get("score"),
                "checks": [
                    {
                        "name": c.get("name"),
                        "pass": c.get("pass"),
                        "expected": c.get("expected"),
                        "actual": c.get("actual"),
                    }
                    for c in r.get("checks") or []
                ],
            }
            for r in d.get("results") or []
        ],
    }


def eval_history(run: str) -> list[dict]:
    out = []
    for p in sorted(EVAL_DIR.glob(f"evaluate-{run[:8]}-*.json"), key=lambda p: p.stat().st_mtime):
        d = json.loads(p.read_text())
        res = d.get("results") or []
        out.append(
            {
                "agent_version": d.get("agent_version"),
                "evaluated_at": d.get("evaluated_at"),
                "passed": sum(1 for r in res if r.get("pass")),
                "total": len(res),
            }
        )
    return out


def code_limits() -> dict:
    """The concurrency and retry limits as the code sets them (defaults of the classes)."""
    import inspect

    out: dict = {}
    try:
        from gc_agent.orchestrator.loop import Orchestrator

        sig = inspect.signature(Orchestrator.__init__).parameters
        for k in ("max_parallel_leads", "max_calls", "max_llm"):
            if k in sig and sig[k].default is not inspect.Parameter.empty:
                out[k] = sig[k].default
    except Exception:  # noqa: BLE001 - the page just shows fewer limits
        pass
    try:
        from gc_agent.api.client import SandboxClient

        sig = inspect.signature(SandboxClient.__init__).parameters
        for k in ("max_attempts", "backoff_base", "backoff_cap"):
            if k in sig and sig[k].default is not inspect.Parameter.empty:
                out[k] = sig[k].default
    except Exception:  # noqa: BLE001
        pass
    return out


def test_summary() -> dict | None:
    """Run the unit tests once and keep the pytest summary line (about 3 s)."""
    import re
    import subprocess

    try:
        r = subprocess.run(
            ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except Exception:  # noqa: BLE001
        return None
    line = next(
        (
            ln
            for ln in reversed(r.stdout.splitlines())
            if " in " in ln and ("passed" in ln or "failed" in ln)
        ),
        "",
    )
    nums = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|error|skipped)", line)}
    return {"summary": line.strip("= ").strip(), **nums, "ok": r.returncode == 0}


def export(db_path: Path, out: Path, run: str | None) -> dict:
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    run = run or latest_run(db)
    since = generation_start(db, run)
    seeds = seed_profiles()

    turns = rows(db, "SELECT * FROM turns WHERE run_id=? ORDER BY occurred_at, id", run)
    actions = rows(db, "SELECT * FROM actions WHERE run_id=? ORDER BY created_at, id", run)
    decisions = rows(
        db, "SELECT * FROM decisions WHERE run_id=? AND at>=? ORDER BY at, id", run, since
    )
    observations = rows(
        db, "SELECT * FROM observations WHERE run_id=? AND at>=? ORDER BY at, id", run, since
    )
    guards = rows(
        db, "SELECT * FROM guard_log WHERE run_id=? AND at>=? ORDER BY at, id", run, since
    )
    llm = rows(
        db,
        "SELECT at, model, ok, latency_s, prompt_tokens, completion_tokens, system, user, output "
        "FROM llm_calls WHERE run_id=? AND at>=? ORDER BY at",
        run,
        since,
    )
    api = rows(
        db,
        "SELECT method, path, status, code, latency_ms, replayed FROM api_calls WHERE run_id=? AND at>=?",
        run,
        since,
    )
    events = rows(db, "SELECT event_type, lead_id, payload FROM events WHERE run_id=?", run)
    memory = {r["lead_id"]: r for r in rows(db, "SELECT * FROM lead_memory WHERE run_id=?", run)}

    agent_version = None
    for r in rows(
        db, "SELECT agent_version FROM eval_results WHERE run_id=? ORDER BY at DESC LIMIT 1", run
    ):
        agent_version = r["agent_version"]

    # ---- lead profiles: the sandbox's own record (patch_lead responses) wins over the seed
    profile: dict[str, dict] = {k: dict(v) for k, v in seeds.items()}
    for a in actions:
        if a["kind"] == "patch_lead" and a["status"] == "done":
            resp = j(a["response"]) or {}
            if not resp.get("id"):
                continue
            p = profile.setdefault(resp["id"], {})
            loc = resp.get("location") or {}
            if resp.get("name"):
                p["name"] = resp["name"]
            if loc.get("city"):
                p["city"] = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
            if resp.get("segment"):
                p["segment"] = resp["segment"]
            if resp.get("deal_stage"):
                p["stage"] = resp["deal_stage"]
            if resp.get("interested_tier"):
                p["crm_tier"] = resp["interested_tier"]

    # ---- per lead
    lead_ids = sorted(
        {t["lead_id"] for t in turns}
        | {a["lead_id"] for a in actions if a["lead_id"]}
        | set(memory)
        | set(seeds)
    )
    timeline: dict[str, list[dict]] = defaultdict(list)
    for t in turns:
        timeline[t["lead_id"]].append(
            {
                "t": t["occurred_at"],
                "type": "message",
                "channel": t["channel"],
                "dir": t["direction"],
                "text": t["text"],
                "subject": t["subject"],
            }
        )
    for o in observations:
        obs = j(o["obs"])
        timeline[o["lead_id"]].append(
            {
                "t": o["at"],
                "type": "understood",
                "channel": o["channel"],
                "source": o["source"],
                "intent": o["intent"],
                "accepts": bool(o["accepts"]),
                "prompt": o["prompt_version"],
                "found": compact_obs(obs),
            }
        )
    for d in decisions:
        tr = j(d["trace"]) or {}
        timeline[d["lead_id"]].append(
            {
                "t": d["at"],
                "type": "decision",
                "signal": d["signal"],
                "phase": d["phase"],
                "tier": d["tier"],
                "reason": tr.get("reason"),
                "need": tr.get("need") or [],
                "moves": tr.get("moves") or [],
                "commands": tr.get("commands") or [],
                "why": tr.get("rec_reasons") or [],
                "certain": tr.get("certain"),
            }
        )
    for g in guards:
        if g["lead_id"]:
            item = guard_item(g)
            item.update({"t": g["at"], "type": "guard"})
            timeline[g["lead_id"]].append(item)
    for a in actions:
        if a["lead_id"] and a["kind"] in TIMELINE_ACTIONS:
            timeline[a["lead_id"]].append(
                {
                    "t": a["created_at"],
                    "type": "action",
                    "kind": a["kind"],
                    "status": a["status"],
                    "error": a["error"],
                    "attempts": a["attempts"],
                    **summarize_action(a["kind"], j(a["request"]), j(a["response"])),
                }
            )

    # consent revocations: a scope of "channel" stops one channel, anything else stops all
    revoked: dict[str, list[dict]] = defaultdict(list)
    approvals: dict[str, list[dict]] = defaultdict(list)
    for e in rows(
        db,
        "SELECT event_type, lead_id, occurred_at, payload FROM events WHERE run_id=? "
        "AND event_type IN ('consent.revoked','customer.approval_recorded') ORDER BY sequence",
        run,
    ):
        pl = ((j(e["payload"]) or {}).get("payload")) or {}
        if e["event_type"] == "consent.revoked":
            revoked[e["lead_id"]].append(
                {"t": e["occurred_at"], "scope": pl.get("scope"), "channel": pl.get("channel")}
            )
        else:
            approvals[e["lead_id"]].append({"t": e["occurred_at"], "quote_id": pl.get("quote_id")})
    by_ref = {t["ref_id"]: t for t in turns if t["ref_id"]}
    out_turns: dict[str, list] = defaultdict(list)
    for t in turns:
        if t["direction"] == "outbound":
            out_turns[t["lead_id"]].append(t)
    rewrites_all: list[dict] = []
    for g in guards:
        if g["decision"] != "rewrite" or not g["lead_id"]:
            continue
        d = j(g["detail"]) or {}
        sent = next((t for t in out_turns[g["lead_id"]] if t["occurred_at"] >= g["at"]), None)
        rewrites_all.append(
            {
                "t": g["at"],
                "lead_id": g["lead_id"],
                "action": g["action_kind"],
                "rules": [
                    {"rule": v.get("rule"), "message": v.get("message")}
                    for v in d.get("violations") or []
                ],
                "draft": g["text"],
                "sent": sent["text"] if sent else None,
                "sent_channel": sent["channel"] if sent else None,
            }
        )
    scenarios: dict[str, str] = {}
    for e in events:
        if e["event_type"] == "persona.selected":
            sc = ((j(e["payload"]) or {}).get("payload") or {}).get("scenario_id")
            if sc and e["lead_id"]:
                scenarios[e["lead_id"]] = sc

    ev = latest_eval(run, agent_version)
    eval_by_lead: dict[str, list] = defaultdict(list)
    for r in (ev or {}).get("results", []):
        eval_by_lead[r["lead_id"]].append({"assertion": r["assertion"], "pass": r["pass"]})

    leads = []
    out_leads = out / "leads"
    out_leads.mkdir(parents=True, exist_ok=True)
    for stale in out_leads.glob("*.json"):
        stale.unlink()
    timelines: dict[str, list[dict]] = {}
    for lid in lead_ids:
        items = sorted(timeline.get(lid, []), key=lambda x: x["t"] or "")
        msgs = [x for x in items if x["type"] == "message"]
        quotes = [
            x
            for x in items
            if x["type"] == "action" and x["kind"] == "create_quote" and x["status"] == "done"
        ]
        orders = [
            x
            for x in items
            if x["type"] == "action" and x["kind"] == "confirm_order" and x["status"] == "done"
        ]
        decs = [x for x in items if x["type"] == "decision"]
        mem = memory.get(lid)
        facts = (j(mem["facts"]) or {}) if mem else {}
        eng = facts.get("engine") or {}
        convo = eng.get("convo") or {}
        perms = convo.get("permissions") or {}
        eprof = eng.get("profile") or {}
        p = profile.get(lid, {})
        langv = (
            (eprof.get("language") or {}).get("value")
            if isinstance(eprof.get("language"), dict)
            else None
        )
        objections = (
            list((eprof.get("objections") or {}).keys())
            if isinstance(eprof.get("objections"), dict)
            else []
        )
        revs = revoked.get(lid, [])
        all_out = bool(convo.get("opted_out_all") or perms.get("opted_out_all")) or any(
            r["scope"] != "channel" for r in revs
        )
        # the audit question: did anything go out on a channel after it was revoked?
        after = 0
        for r in revs:
            for t in out_turns.get(lid, []):
                if t["occurred_at"] > r["t"] and (
                    r["scope"] != "channel" or t["channel"] == r["channel"]
                ):
                    after += 1
        consent = {
            "permissions": {k: perms.get(k) for k in ("voice", "whatsapp", "email")}
            if perms
            else None,
            "source": perms.get("consent_source"),
            "opted_out_all": all_out,
            "revoked": revs,
            "sends_after_revoke": after,
        }
        # what the agent learned, each with where it came from
        learned = []
        for key in (
            "roles",
            "goals",
            "budget",
            "price_sensitivity",
            "requested_tier",
            "seats",
            "evidence",
            "language",
            "preferred_channel",
        ):
            f = eprof.get(key)
            if not isinstance(f, dict) or not f.get("value"):
                continue
            src = by_ref.get(f.get("ref"))
            learned.append(
                {
                    "key": key,
                    "value": f["value"],
                    "source": f.get("source"),
                    "confidence": f.get("confidence"),
                    "channel": src["channel"] if src else None,
                    "t": src["occurred_at"] if src else None,
                    "quote": (src["text"][:200] if src else None),
                }
            )
        for k, v in (eprof.get("objections") or {}).items():
            learned.append({"key": "objection", "value": k, "source": "customer", "state": v})
        # the sales journey, one milestone per step
        yes = next((x for x in items if x["type"] == "understood" and x["accepts"]), None)
        yes_msg = None
        if yes:
            yes_msg = next(
                (m for m in reversed(msgs) if m["dir"] == "inbound" and m["t"] <= yes["t"]), None
            )
        holds = [
            x
            for x in items
            if x["type"] == "action" and x["kind"] == "create_hold" and x["status"] == "done"
        ]
        first_out = next((m for m in msgs if m["dir"] == "outbound"), None)
        call = next(
            (
                x
                for x in items
                if x["type"] == "action" and x["kind"] == "start_call" and x["status"] == "done"
            ),
            None,
        )
        if call and (not first_out or call["t"] < first_out["t"]):
            first_out = {"t": call["t"], "channel": "voice"}
        first_in = next((m for m in msgs if m["dir"] == "inbound"), None)
        journey = [
            {"step": "contacted", "t": first_out["t"], "channel": first_out["channel"]}
            if first_out
            else None,
            {"step": "replied", "t": first_in["t"], "channel": first_in["channel"]}
            if first_in
            else None,
            {
                "step": "quoted",
                "t": quotes[-1]["t"],
                "price": quotes[-1]["price"],
                "tier": quotes[-1]["tier"],
                "code": quotes[-1]["code"],
            }
            if quotes
            else None,
            {
                "step": "said_yes",
                # when the customer wrote it, not when extract finished reading it
                "t": (yes_msg or yes)["t"],
                "channel": yes["channel"],
                "text": (yes_msg or {}).get("text", "")[:240],
            }
            if yes
            else None,
            {"step": "held", "t": holds[-1]["t"], "hold_id": holds[-1]["hold_id"]}
            if holds
            else None,
            {
                "step": "ordered",
                "t": orders[-1]["t"],
                "order_id": orders[-1]["order_id"],
                "price": orders[-1]["price"],
            }
            if orders
            else None,
        ]
        status = "not_reached"
        if all_out:
            status = "opted_out"
        elif orders:
            status = "booked"
        elif quotes:
            status = "quoted"
        elif any(m["dir"] == "inbound" for m in msgs):
            status = "talking"
        elif msgs:
            status = "contacted"
        if eng.get("crm_booked_without_order") and status in ("not_reached", "contacted"):
            status = "booked_before"
        if status == "not_reached":
            # The sandbox holds 1,000 personas; only the leads this run worked are exported.
            continue
        summary = {
            "id": lid,
            "name": p.get("name") or lid,
            "city": p.get("city"),
            "segment": p.get("segment"),
            "budget": p.get("budget"),
            "stage": eng.get("deal_stage") or p.get("stage"),
            "status": status,
            "scenario": scenarios.get(lid),
            "language": langv,
            "channels": sorted({m["channel"] for m in msgs}),
            "permissions": {k: perms.get(k) for k in ("voice", "whatsapp", "email")}
            if perms
            else None,
            "messages_out": sum(1 for m in msgs if m["dir"] == "outbound"),
            "messages_in": sum(1 for m in msgs if m["dir"] == "inbound"),
            "first": msgs[0]["t"] if msgs else None,
            "last": items[-1]["t"] if items else None,
            "phase": decs[-1]["phase"] if decs else None,
            "tier": (orders[-1].get("tier") if orders else None)
            or (decs[-1]["tier"] if decs else None)
            or eprof.get("crm_tier"),
            "quotes": len(quotes),
            "quoted_price": quotes[-1]["price"] if quotes else None,
            "order": {
                "id": orders[-1]["order_id"],
                "price": orders[-1]["price"],
                "tier": orders[-1]["tier"],
            }
            if orders
            else None,
            "objections": objections,
            "decisions": len(decs),
            "eval": eval_by_lead.get(lid, []),
            "consent": consent,
            "learned": learned,
            "journey": [s for s in journey if s],
            "rewrites": sum(1 for r in rewrites_all if r["lead_id"] == lid),
            "reason": decs[-1]["reason"] if decs else None,
            "why": decs[-1]["why"] if decs else [],
            "need": decs[-1]["need"] if decs else [],
        }
        leads.append(summary)
        timelines[lid] = items
        (out_leads / f"{lid}.json").write_text(
            json.dumps({"lead": summary, "timeline": items}, ensure_ascii=False, indent=0)
        )

    # ---- totals
    msg_by_ch = Counter((t["channel"], t["direction"]) for t in turns)
    calls = [a for a in actions if a["kind"] == "start_call" and a["status"] == "done"]
    orders_all = [
        summarize_action("confirm_order", j(a["request"]), j(a["response"]))
        for a in actions
        if a["kind"] == "confirm_order" and a["status"] == "done"
    ]
    gdec = Counter(g["decision"] for g in guards)
    rules = Counter(
        v["rule"] for g in guards for v in (j(g["detail"]) or {}).get("violations") or []
    )
    lat = sorted(r["latency_s"] for r in llm if r["latency_s"])
    api_err = sum(1 for r in api if r["status"] and r["status"] >= 400)
    times = [t["occurred_at"] for t in turns] + [a["created_at"] for a in actions]
    reached = [ld for ld in leads if ld["messages_out"]]
    replied = [ld for ld in leads if ld["messages_in"]]
    names = {ld["id"]: ld["name"] for ld in leads}

    # orders, each with the quote it came from and the customer's yes
    orders_table = []
    for ld in leads:
        if not ld["order"]:
            continue
        steps = {s["step"]: s for s in ld["journey"]}
        orders_table.append(
            {
                "lead_id": ld["id"],
                "name": ld["name"],
                "tier": ld["order"]["tier"],
                "price": ld["order"]["price"],
                "order_id": ld["order"]["id"],
                "code": (steps.get("quoted") or {}).get("code"),
                "quoted_at": (steps.get("quoted") or {}).get("t"),
                "yes_at": (steps.get("said_yes") or {}).get("t"),
                "yes_channel": (steps.get("said_yes") or {}).get("channel"),
                "yes_text": (steps.get("said_yes") or {}).get("text"),
                "hold_id": (steps.get("held") or {}).get("hold_id"),
                "ordered_at": (steps.get("ordered") or {}).get("t"),
                "orders_for_lead": sum(
                    1
                    for a in actions
                    if a["lead_id"] == ld["id"]
                    and a["kind"] == "confirm_order"
                    and a["status"] == "done"
                ),
            }
        )
    orders_table.sort(key=lambda o: o["ordered_at"] or "")

    # one activity log across leads: every API write, call and consent change, newest first
    activity = []
    for a in actions:
        if not a["lead_id"]:
            continue
        s = summarize_action(a["kind"], j(a["request"]), j(a["response"]))
        req = j(a["request"]) or {}
        if a["kind"] == "send_message":
            s = {"channel": req.get("channel")}
        activity.append(
            {
                "t": a["created_at"],
                "lead_id": a["lead_id"],
                "name": names.get(a["lead_id"]),
                "kind": a["kind"],
                "status": a["status"],
                "attempts": a["attempts"],
                "key": a["idempotency_key"][:16] if a["idempotency_key"] else None,
                **s,
            }
        )
    for lid, revs in revoked.items():
        for r in revs:
            activity.append(
                {
                    "t": r["t"],
                    "lead_id": lid,
                    "name": names.get(lid),
                    "kind": "consent_revoked",
                    "status": "event",
                    "channel": r["channel"],
                    "scope": r["scope"],
                }
            )
    activity.sort(key=lambda x: x["t"] or "", reverse=True)
    for r in rewrites_all:
        r["name"] = names.get(r["lead_id"])

    # ---- reliability: the rewrite loop, failures and what happened next, API, events, limits
    chains: Counter = Counter()
    open_chain: dict = {}
    for g in sorted(guards, key=lambda g: (g["lead_id"] or "", g["at"])):
        if g["action_kind"] not in ("send_message", "voice_turn"):
            continue
        k = (g["lead_id"], g["action_kind"])
        n = open_chain.get(k, 0) + 1
        if g["decision"] == "rewrite":
            open_chain[k] = n
            continue
        open_chain[k] = 0
        chains["blocked" if g["decision"] == "deny" else min(n, 4)] += 1
    templates = Counter()
    for a in actions:
        if a["kind"] in ("send_message", "voice_turn"):
            tid = (j(a["request"]) or {}).get("template_id")
            if tid:
                templates[tid] += 1
    failures = []
    by_lead_actions: dict[str, list] = defaultdict(list)
    for a in actions:
        by_lead_actions[a["lead_id"]].append(a)
    for a in actions:
        if a["status"] != "failed":
            continue
        err = a["error"] or ""
        code = next(
            (
                c
                for c in (
                    "SIMULATION_NOT_ACTIVE",
                    "PRECONDITION_FAILED",
                    "IDEMPOTENCY",
                    "RATE_LIMITED",
                    "NOT_FOUND",
                    "CONFLICT",
                )
                if c in err
            ),
            None,
        )
        status = next((int(x) for x in err.split() if x.isdigit() and len(x) == 3), None)
        nxt = next(
            (
                b
                for b in by_lead_actions[a["lead_id"]]
                if b["created_at"] > a["created_at"] and b["kind"] not in ("end_call",)
            ),
            None,
        )
        nxt_req = (j(nxt["request"]) or {}) if nxt else {}
        msg = next(
            (
                b
                for b in by_lead_actions[a["lead_id"]]
                if b["created_at"] > a["created_at"]
                and b["kind"] == "send_message"
                and b["status"] == "done"
            ),
            None,
        )
        failures.append(
            {
                "t": a["created_at"],
                "lead_id": a["lead_id"],
                "name": names.get(a["lead_id"]),
                "kind": a["kind"],
                "status": status,
                "code": code,
                "error": err[:220],
                "attempts": a["attempts"],
                "next": {
                    "t": nxt["created_at"],
                    "kind": nxt["kind"],
                    "status": nxt["status"],
                    "channel": nxt_req.get("channel"),
                    "fields": nxt_req.get("fields"),
                }
                if nxt
                else None,
                "then_message": {
                    "t": msg["created_at"],
                    "channel": (j(msg["request"]) or {}).get("channel"),
                }
                if msg
                else None,
            }
        )
    api_status = Counter()
    for r in api:
        st = r["status"] or 0
        api_status["2xx" if 200 <= st < 300 else str(st) if st else "network"] += 1
    api_lat = sorted(r["latency_ms"] for r in api if r["latency_ms"] is not None)
    guard_lat = sorted(
        g["latency_ms"] for g in guards if g["classifier"] == "jev" and g["latency_ms"] is not None
    )
    ev_types = Counter(e["event_type"] for e in events)
    ev_err = db.execute(
        "SELECT COUNT(*) FROM events WHERE run_id=? AND process_error IS NOT NULL", (run,)
    ).fetchone()[0]
    timed_out = ev_types.get("simulation.timed_out", 0)
    reliability = {
        "sends": {
            "total": sum(v for k, v in chains.items()),
            "first_try": chains.get(1, 0),
            "one_rewrite": chains.get(2, 0),
            "two_rewrites": chains.get(3, 0),
            "template": chains.get(4, 0),
            "blocked": chains.get("blocked", 0),
        },
        "templates": dict(templates),
        "extract": {
            "read": sum(1 for o in observations if o["source"] == "extract"),
            "failed": sum(1 for o in observations if o["source"] == "extract_failed"),
            "opt_out_only": sum(1 for o in observations if o["source"] == "opt_out"),
        },
        "failures": failures,
        "api": {
            "calls": len(api),
            "by_status": dict(api_status),
            "rate_limited": api_status.get("429", 0),
            "replayed": sum(1 for r in api if r["replayed"]),
            "retried_writes": sum(1 for a in actions if (a["attempts"] or 0) > 1),
            "p50_ms": round(api_lat[len(api_lat) // 2]) if api_lat else None,
            "p95_ms": round(api_lat[int(len(api_lat) * 0.95)]) if api_lat else None,
        },
        "guard_p50_ms": round(guard_lat[len(guard_lat) // 2]) if guard_lat else None,
        "events": {
            "unique": len(events),
            "by_type": dict(ev_types.most_common()),
            "errors": ev_err,
            "calls_timed_out": timed_out,
        },
        "orders": {
            "leads_with_two": sum(1 for o in orders_table if o["orders_for_lead"] > 1),
            "confirm_retries": sum(
                1 for a in actions if a["kind"] == "confirm_order" and (a["attempts"] or 0) > 1
            ),
        },
        "limits": code_limits(),
        "tests": test_summary(),
    }

    run_doc = {
        "run_id": run,
        "agent_version": agent_version or (ev or {}).get("agent_version"),
        "exported_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": {"start": min(times) if times else None, "end": max(times) if times else None},
        "totals": {
            "personas": len(lead_ids),
            "leads": len(leads),
            "reached": len(reached),
            "replied": len(replied),
            "quoted": sum(1 for ld in leads if ld["quotes"]),
            "booked": len(orders_all),
            "revenue_usd": round(sum(o["price"] or 0 for o in orders_all), 2),
            "opted_out": sum(1 for ld in leads if ld["status"] == "opted_out"),
            "channel_revoked": sum(
                1 for ld in leads if ld["consent"]["revoked"] and ld["status"] != "opted_out"
            ),
            "sends_after_revoke": sum(ld["consent"]["sends_after_revoke"] for ld in leads),
            "rewrites": len(rewrites_all),
            "calls": len(calls),
            "messages": {f"{ch}_{d}": n for (ch, d), n in sorted(msg_by_ch.items())},
            "quotes": sum(
                1 for a in actions if a["kind"] == "create_quote" and a["status"] == "done"
            ),
            "holds": sum(
                1 for a in actions if a["kind"] == "create_hold" and a["status"] == "done"
            ),
            "decisions": len(decisions),
            "observations": len(observations),
        },
        "orders_by_tier": dict(Counter(o["tier"] for o in orders_all)),
        "orders": orders_table,
        "rewrites": rewrites_all,
        "activity": activity,
        "reliability": reliability,
        "tiers": TIER_NAMES,
        "guard": {
            "checks": len(guards),
            "by_decision": dict(gdec),
            "rules": dict(rules.most_common(8)),
            "degraded": sum(1 for g in guards if g["degraded"]),
            "jev": jev_cost(guards, len(leads)),
        },
        "llm": {
            "calls": len(llm),
            "models": dict(Counter(r["model"] for r in llm)),
            "failed": sum(1 for r in llm if not r["ok"]),
            "p50_s": round(lat[len(lat) // 2], 2) if lat else None,
            "p90_s": round(lat[int(len(lat) * 0.9)], 2) if lat else None,
            "cost": llm_cost(
                llm,
                len(leads),
                len(orders_all),
                round(sum(o["price"] or 0 for o in orders_all), 2),
            ),
        },
        "speed": {
            **reply_speed(timelines),
            "yes_to_order_s": yes_to_order(orders_table),
        },
        "api": {"calls": len(api), "errors": api_err},
        "eval": ev,
        "eval_history": eval_history(run),
        "leads": leads,
    }
    (out / "run.json").write_text(json.dumps(run_doc, ensure_ascii=False, indent=0))
    db.close()
    return run_doc


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--run", default=None)
    ap.add_argument("--watch", type=float, default=0, help="re-export every N seconds")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    while True:
        d = export(a.db, a.out, a.run)
        t = d["totals"]
        print(
            f"{d['run_id'][:8]} {d['agent_version']}: {t['reached']} reached, {t['replied']} replied, "
            f"{t['booked']} booked (${t['revenue_usd']}) → {a.out}"
        )
        if not a.watch:
            break
        time.sleep(a.watch)


if __name__ == "__main__":
    main()
