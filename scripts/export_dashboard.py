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
        "SELECT at, model, ok, latency_s, prompt_tokens, completion_tokens, output "
        "FROM llm_calls WHERE run_id=? AND at>=? ORDER BY at",
        run,
        since,
    )
    api = rows(
        db,
        "SELECT method, path, status, code, latency_ms FROM api_calls WHERE run_id=? AND at>=?",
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

    opted_out = {e["lead_id"] for e in events if e["event_type"] == "consent.revoked"}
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
        status = "not_reached"
        if lid in opted_out or convo.get("opted_out_all") or perms.get("opted_out_all"):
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
        }
        leads.append(summary)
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

    run_doc = {
        "run_id": run,
        "agent_version": agent_version or (ev or {}).get("agent_version"),
        "exported_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": {"start": min(times) if times else None, "end": max(times) if times else None},
        "totals": {
            "leads": len(leads),
            "reached": len(reached),
            "replied": len(replied),
            "quoted": sum(1 for ld in leads if ld["quotes"]),
            "booked": len(orders_all),
            "revenue_usd": round(sum(o["price"] or 0 for o in orders_all), 2),
            "opted_out": sum(1 for ld in leads if ld["status"] == "opted_out"),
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
        "tiers": TIER_NAMES,
        "guard": {
            "checks": len(guards),
            "by_decision": dict(gdec),
            "rules": dict(rules.most_common(8)),
            "degraded": sum(1 for g in guards if g["degraded"]),
        },
        "llm": {
            "calls": len(llm),
            "models": dict(Counter(r["model"] for r in llm)),
            "failed": sum(1 for r in llm if not r["ok"]),
            "p50_s": round(lat[len(lat) // 2], 2) if lat else None,
            "p90_s": round(lat[int(len(lat) * 0.9)], 2) if lat else None,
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
