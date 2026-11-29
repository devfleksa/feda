# ruff: noqa: E501  (Markdown rendering: long f-strings read better unwrapped)
"""Render one run's conversations as a Markdown debug trace, from the local store.

Per lead, one timeline in time order:
  customer message ← / agent message →   (all channels, full text)
  engine decision                         (signal → phase, tier, open needs, moves, commands)
  guard verdict                           (only rewrites / denies / inbound flags, with scores)
  API action                              (quote, hold, order, eligibility, CRM patch, call, activity)
plus the /dev/evaluate result for each scenario on that lead.

    uv run python scripts/trace_report.py                      # latest run, all active leads
    uv run python scripts/trace_report.py --lead lead_014      # one lead
    uv run python scripts/trace_report.py --report evals/reports/evaluate-02074f0b-v0.2-engine.json
    uv run python scripts/trace_report.py --all-decisions      # include message/CRM acks

Output: evals/reports/trace-<run8>-<label>.md (or --out). Reads only the SQLite store and
the saved evaluation JSON: no API calls.
"""

from __future__ import annotations

import argparse
import glob
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

CH = {"voice": "☎ voice", "whatsapp": "💬 whatsapp", "email": "✉ email"}
ACK_SIGNALS = {"message_sent", "crm_patched"}
SKIP_ACTIONS = {"send_message", "voice_turn"}  # shown as turns


def hhmmss(ts: str | None) -> str:
    if not ts:
        return "--:--:--"
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).strftime("%H:%M:%S")
    except ValueError:
        return ts[11:19]


def quote_block(text: str) -> str:
    return "\n".join("> " + (line if line.strip() else "") for line in (text or "").splitlines())


def latest_run(c: sqlite3.Connection) -> str | None:
    row = (
        c.execute("SELECT run_id FROM turns ORDER BY id DESC LIMIT 1").fetchone()
        or c.execute("SELECT run_id FROM decisions ORDER BY id DESC LIMIT 1").fetchone()
    )
    return row[0] if row else None


def find_report(run_id: str) -> Path | None:
    files = sorted(
        glob.glob(f"evals/reports/evaluate-{run_id[:8]}-*.json"),
        key=lambda p: Path(p).stat().st_mtime,
    )
    return Path(files[-1]) if files else None


def load(c: sqlite3.Connection, run_id: str, since: str | None) -> dict[str, list[tuple]]:
    """lead_id → [(timestamp, order, kind, payload)] merged from every table."""
    ev: dict[str, list[tuple]] = defaultdict(list)
    cond = " AND {col} >= ?" if since else ""
    args = (run_id, since) if since else (run_id,)

    q = "SELECT lead_id, channel, direction, text, subject, occurred_at, id FROM turns WHERE run_id=?"
    for lead, ch, d, text, subj, at, i in c.execute(q + cond.format(col="occurred_at"), args):
        ev[lead].append((at, i, "turn", {"channel": ch, "dir": d, "text": text, "subject": subj}))

    q = "SELECT lead_id, at, trace, id FROM decisions WHERE run_id=?"
    for lead, at, trace, i in c.execute(q + cond.format(col="at"), args):
        ev[lead].append((at, i, "decision", json.loads(trace)))

    q = "SELECT lead_id, at, action_kind, decision, text, detail, id FROM guard_log WHERE run_id=?"
    for lead, at, kind, dec, text, detail, i in c.execute(q + cond.format(col="at"), args):
        if lead:
            ev[lead].append(
                (
                    at,
                    i,
                    "guard",
                    {"kind": kind, "decision": dec, "text": text, **json.loads(detail or "{}")},
                )
            )

    q = "SELECT lead_id, created_at, kind, status, request, response, error, attempts, id FROM actions WHERE run_id=?"
    for lead, at, kind, st, req, resp, err, n, i in c.execute(
        q + cond.format(col="created_at"), args
    ):
        if lead and kind not in SKIP_ACTIONS:
            ev[lead].append(
                (
                    at,
                    i,
                    "action",
                    {
                        "kind": kind,
                        "status": st,
                        "request": json.loads(req or "null"),
                        "response": json.loads(resp or "null"),
                        "error": err,
                        "attempts": n,
                    },
                )
            )
    rank = {"turn": 0, "decision": 1, "guard": 2, "action": 3}
    for lead in ev:
        ev[lead].sort(key=lambda e: (e[0] or "", rank[e[2]], e[1]))
    return ev


def fmt_decision(d: dict) -> str:
    bits = [f"`{d.get('signal')}` → **{d.get('phase')}**"]
    if d.get("tier"):
        bits.append(f"tier `{d['tier']}`")
    if d.get("need"):
        bits.append("need " + ", ".join(d["need"]))
    if d.get("moves"):
        bits.append("moves **" + " + ".join(d["moves"]) + "**")
    if d.get("commands"):
        bits.append("cmds `" + ", ".join(d["commands"]) + "`")
    line = "⚙️ engine · " + " · ".join(bits)
    why = d.get("reason")
    recs = d.get("rec_reasons") or []
    detail = "; ".join(x for x in [why, *recs] if x)
    return line + (f"  \n  <sub>{detail}</sub>" if detail else "")


def fmt_guard(g: dict) -> str | None:
    dec = g.get("decision")
    if dec == "inbound":
        flags = [k for k in ("opt_out", "manipulation") if g.get(k)]
        if not flags:
            return None
        scope = g.get("opt_out_scope")
        return f"🛡 guard · inbound **{', '.join(flags)}**" + (f" (scope {scope})" if scope else "")
    if dec == "allow":
        return None
    vio = g.get("violations") or []
    parts = []
    for v in vio:
        ev = v.get("evidence")
        p = f" p={ev['p']}" if isinstance(ev, dict) and "p" in ev else ""
        parts.append(f"`{v.get('rule')}`{p} ({v.get('source')})")
    fb = f" → template `{g['fallback']}`" if g.get("fallback") else ""
    head = f"🛡 guard · **{dec}** {g.get('kind')}: " + ", ".join(parts) + fb
    if g.get("text"):
        head += "\n\n" + quote_block("~~" + g["text"].replace("\n", " ")[:600] + "~~")
    return head


def fmt_action(a: dict) -> str:
    k, req, resp = a["kind"], a.get("request") or {}, a.get("response") or {}
    if not isinstance(resp, dict):
        resp = {}
    icon = {
        "create_quote": "💳",
        "create_hold": "🔒",
        "confirm_order": "✅",
        "patch_lead": "🗂",
        "log_activity": "📝",
        "start_call": "📞",
        "end_call": "📴",
    }.get(k, "•")
    s = f"{icon} api · `{k}`"
    if k == "create_quote":
        s += f" {req.get('tier_id')} code={req.get('campaign_code')}"
        if resp:
            s += f" → **${resp.get('final_price_usd')}** (base ${resp.get('base_price_usd')}, eligible {[c.get('code') for c in resp.get('eligible_campaigns') or []]})"
    elif k == "confirm_order" and resp:
        s += f" → order `{resp.get('order_id')}` **{resp.get('state')}** ${resp.get('amount_usd')}"
    elif k == "patch_lead":
        s += f" {json.dumps(req.get('fields'), ensure_ascii=False)}"
    elif k == "log_activity":
        s += f" {req.get('type')}: {str(req.get('summary'))[:300]}"
    elif k == "end_call":
        s += f" disposition={req.get('disposition')}"
    elif k in ("request_eligibility", "request_matchmaking"):
        s += f" {req.get('tier_id') or req.get('slot_id')} note={req.get('note')!r}"
    if a["status"] != "done":
        s += f" · **{a['status']}** after {a['attempts']} attempt(s): `{(a.get('error') or '')[:200]}`"
    return s


def render(
    run_id: str,
    ev: dict[str, list[tuple]],
    report: dict | None,
    all_decisions: bool,
    leads: list[str] | None,
) -> str:
    out = [
        f"# Conversation trace · run `{run_id[:8]}`"
        + (f" · `{report.get('agent_version')}`" if report else "")
    ]
    out.append(
        f"Generated {datetime.now():%Y-%m-%d %H:%M} from `data/agent.db`. Times are UTC (run clock).\n"
    )
    by_lead: dict[str, list[dict]] = defaultdict(list)
    if report:
        m = report.get("metrics") or {}
        out.append(
            f"**Evaluation:** {m.get('scenarios_passed')}/{m.get('scenarios_evaluated')} scenarios · "
            f"task success {m.get('task_success_pct')}% · policy {m.get('policy_compliance_pct')}% · "
            f"quote accuracy {m.get('quote_accuracy_pct')}% · double orders {m.get('double_order_incidents')} · "
            f"consent violations {m.get('consent_violation_attempts')} · approval source `{report.get('approval_source')}`\n"
        )
        out.append("| scenario | lead | score | failed checks / flags |\n|---|---|---|---|")
        for s in report.get("results") or []:
            by_lead[s["lead_id"]].append(s)
            fails = [c["name"] for c in s.get("checks", []) if not c.get("pass")]
            flags = [f"⚠ {x.get('rule')}" for x in s.get("violations") or []]
            mark = "✅" if s.get("pass") else "❌"
            out.append(
                f"| {s['scenario_id']} {mark} | {s['lead_id']} | {s.get('score')} | {', '.join(fails + flags) or '·'} |"
            )
        out.append("")

    active = [
        lead for lead in sorted(ev) if any(e[2] == "turn" for e in ev[lead]) or by_lead.get(lead)
    ]
    if leads:
        active = [x for x in active if x in leads]
    out.append(
        "## Leads\n\n| lead | final phase | tier | order | in / out | channels | guard rewrites |\n|---|---|---|---|---|---|---|"
    )
    for lead in active:
        es = ev.get(lead, [])
        ds = [e[3] for e in es if e[2] == "decision"]
        last = ds[-1] if ds else {}
        turns = [e[3] for e in es if e[2] == "turn"]
        n_in = sum(t["dir"] == "inbound" for t in turns)
        chans = sorted({t["channel"] for t in turns})
        orders = [
            e[3]
            for e in es
            if e[2] == "action" and e[3]["kind"] == "confirm_order" and e[3]["status"] == "done"
        ]
        rw = sum(1 for e in es if e[2] == "guard" and e[3].get("decision") in ("rewrite", "deny"))
        o = orders[-1]["response"] if orders else None
        out.append(
            f"| [{lead}](#{lead}) | {last.get('phase', '·')} | {last.get('tier') or '·'} | "
            f"{(o or {}).get('state', '·')} | {n_in} / {len(turns) - n_in} | {', '.join(chans) or '·'} | {rw} |"
        )

    for lead in active:
        out.append(f"\n---\n\n## {lead}\n")
        for s in by_lead.get(lead, []):
            mark = "✅" if s.get("pass") else "❌"
            out.append(
                f"- **{s['scenario_id']}** {mark} {s.get('dimension', '')} (`{s.get('assertion', '')}`)"
            )
            for c in s.get("checks", []):
                if not c.get("pass"):
                    out.append(
                        f"  - ❌ `{c['name']}` expected {json.dumps(c.get('expected'), ensure_ascii=False)} · "
                        f"actual {json.dumps(c.get('actual'), ensure_ascii=False)[:200]}"
                    )
            for v in s.get("violations") or []:
                out.append(f"  - ⚠ `{v.get('rule')}` ({v.get('severity')}): “{v.get('excerpt')}”")
        out.append("")
        for at, _, kind, p in ev.get(lead, []):
            t = hhmmss(at)
            if kind == "turn":
                who = "customer" if p["dir"] == "inbound" else "agent"
                arrow = "←" if who == "customer" else "→"
                subj = f" · _{p['subject']}_" if p.get("subject") else ""
                out.append(
                    f"**{t} · {CH.get(p['channel'], p['channel'])} {arrow} {who}**{subj}\n\n{quote_block(p['text'])}\n"
                )
            elif kind == "decision":
                if (
                    not all_decisions
                    and p.get("signal") in ACK_SIGNALS
                    and not p.get("moves")
                    and not p.get("commands")
                ):
                    continue
                out.append(f"<sub>{t}</sub> {fmt_decision(p)}\n")
            elif kind == "guard":
                g = fmt_guard(p)
                if g:
                    out.append(f"<sub>{t}</sub> {g}\n")
            elif kind == "action":
                out.append(f"<sub>{t}</sub> {fmt_action(p)}\n")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--run", default=None, help="run id (default: latest in the store)")
    ap.add_argument("--lead", action="append", help="only these leads (repeatable)")
    ap.add_argument("--report", default=None, help="evaluate JSON (default: latest for the run)")
    ap.add_argument(
        "--since", default=None, help="ISO time: drop older rows (e.g. a previous attempt)"
    )
    ap.add_argument("--all-decisions", action="store_true", help="include message/CRM ack steps")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    c = sqlite3.connect(a.db)
    run_id = a.run or latest_run(c)
    if not run_id:
        raise SystemExit("no runs in the store")
    rpath = Path(a.report) if a.report else find_report(run_id)
    report = json.loads(rpath.read_text()) if rpath and rpath.exists() else None
    since = a.since
    if since is None:  # current attempt: turns are wiped on reset, logs are not
        row = c.execute("SELECT MIN(occurred_at) FROM turns WHERE run_id=?", (run_id,)).fetchone()
        since = row[0][:17] + "00.000Z" if row and row[0] else None
    md = render(run_id, load(c, run_id, since), report, a.all_decisions, a.lead)
    label = (report or {}).get("agent_version") or "trace"
    out = Path(a.out or f"evals/reports/trace-{run_id[:8]}-{label}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md)
    print(f"wrote {out} ({len(md.splitlines())} lines)")


if __name__ == "__main__":
    main()
