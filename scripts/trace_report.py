# ruff: noqa: E501  (Markdown rendering: long f-strings read better unwrapped)
"""Render one run as a Markdown debug trace: who said what to whom, and why.

Sources:
- the sandbox's own records (default): GET /leads, /simulations/{id} (server turns,
  start/end, server summary), /messages (threads, status, in_reply_to). These are the
  truth for *what was said and when*; read-only GETs.
- our local store (data/agent.db): what the agent thought: what extract understood from
  each customer message, the engine decision behind each agent message, guard
  rejections, API actions (quotes, holds, orders, CRM).

    uv run python scripts/trace_report.py                     # latest run, all active leads
    uv run python scripts/trace_report.py --lead lead_014     # one lead
    uv run python scripts/trace_report.py --offline           # store only (no API)

Output: evals/reports/trace-<run8>-<label>.md
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ICON = {"voice": "📞", "whatsapp": "💬", "email": "✉️"}
WHO = {"customer": "👤 **Customer**", "agent": "🤖 **Agent**"}
TRACKED = (
    "create_quote",
    "create_hold",
    "confirm_order",
    "patch_lead",
    "log_activity",
    "request_eligibility",
    "request_matchmaking",
    "start_call",
    "end_call",
)


# --------------------------------------------------------------------- utils


def ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def hms(s: str | None) -> str:
    t = ts(s)
    return t.strftime("%H:%M:%S.") + f"{t.microsecond // 100000}" if t else "--:--:--"


def secs(a: str | None, b: str | None) -> str:
    ta, tb = ts(a), ts(b)
    return f"{(tb - ta).total_seconds():.0f} s" if ta and tb else "?"


def quote(text: str) -> str:
    return "\n".join("> " + line for line in (text or "").strip().splitlines()) or "> _(empty)_"


def one_line(text: str, n: int = 90) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def norm(text: str | None) -> str:
    return " ".join((text or "").split())


# --------------------------------------------------------------- local store


class Store:
    def __init__(self, path: str, run_id: str | None):
        self.c = sqlite3.connect(path)
        self.run_id = run_id or self._latest()
        self._since = self._attempt_start()

    def _latest(self) -> str | None:
        r = self.c.execute("SELECT run_id FROM turns ORDER BY id DESC LIMIT 1").fetchone()
        return r[0] if r else None

    def _attempt_start(self) -> str:
        """This attempt only: turns/actions are wiped on reset, the logs are not."""
        r = self.c.execute(
            "SELECT MIN(created_at) FROM actions WHERE run_id=?", (self.run_id,)
        ).fetchone()
        return (r[0] or "")[:16]

    def rows(self, sql: str, *args):
        return self.c.execute(sql, (self.run_id, *args)).fetchall()

    def decisions(self, lead: str) -> list[dict]:
        out = []
        for at, trace in self.rows(
            "SELECT at, trace FROM decisions WHERE run_id=? AND lead_id=? AND at>=? ORDER BY id",
            lead,
            self._since,
        ):
            d = json.loads(trace)
            d["at"] = at
            out.append(d)
        return out

    def guard(self, lead: str) -> list[dict]:
        return [
            {"at": at, "kind": kind, "decision": dec, "text": text, **json.loads(detail or "{}")}
            for at, kind, dec, text, detail in self.rows(
                "SELECT at, action_kind, decision, text, detail FROM guard_log WHERE run_id=? AND lead_id=? AND at>=? ORDER BY id",
                lead,
                self._since,
            )
        ]

    def actions(self, lead: str) -> list[dict]:
        return [
            {
                "at": at,
                "kind": kind,
                "status": st,
                "request": json.loads(req or "null") or {},
                "response": json.loads(resp or "null") or {},
                "error": err,
                "attempts": n,
            }
            for at, kind, st, req, resp, err, n in self.rows(
                "SELECT created_at, kind, status, request, response, error, attempts FROM actions WHERE run_id=? AND lead_id=? ORDER BY id",
                lead,
            )
        ]

    def extractions(self) -> dict[str, dict]:
        """customer text → what extract understood. Read from the ``observations`` table
        (one row per message); runs recorded before it existed fall back to parsing
        the logged extract prompts in ``llm_calls``."""
        out: dict[str, dict] = {}
        try:
            for text, obs in self.rows(
                "SELECT text, obs FROM observations WHERE run_id=? AND at>=? ORDER BY id",
                self._since,
            ):
                if obs:
                    out[norm(text)] = json.loads(obs)
        except sqlite3.OperationalError:  # store created before the observations table
            pass
        if out:
            return out
        for user, output, ok in self.rows(
            "SELECT user, output, ok FROM llm_calls WHERE run_id=? AND at>=? ORDER BY id",
            self._since,
        ):
            try:
                u = json.loads(user or "{}")
                if "customer_text" in u and ok and output:
                    out[norm(u["customer_text"])] = json.loads(output)
            except (json.JSONDecodeError, TypeError):
                continue
        return out

    def active_leads(self) -> list[str]:
        return [r[0] for r in self.rows("SELECT DISTINCT lead_id FROM turns WHERE run_id=?")]

    def store_turns(self, lead: str) -> list[dict]:
        return [
            {
                "at": at,
                "channel": ch,
                "direction": d,
                "text": t,
                "thread_id": th or ch,
                "subject": sj,
                "created_at": at,
            }
            for at, ch, d, t, th, sj in self.rows(
                "SELECT occurred_at, channel, direction, text, thread_id, subject FROM turns WHERE run_id=? AND lead_id=? ORDER BY occurred_at, id",
                lead,
            )
        ]


# ------------------------------------------------------------ sandbox truth


async def fetch_server(leads: list[str]) -> dict:
    from gc_agent.api import SandboxClient
    from gc_agent.config import get_settings

    out: dict = {
        "leads": {},
        "sims": defaultdict(list),
        "msgs": defaultdict(list),
        "orders": defaultdict(list),
    }
    async with SandboxClient.from_settings(get_settings()) as api:
        out["leads"] = {x["id"]: x for x in await api.list_leads()}
        for lead in leads:
            for s in await api.list_simulations(lead):
                out["sims"][lead].append(await api.get_simulation(s["simulation_id"]))
            out["msgs"][lead] = await api.list_messages(lead_id=lead)
            out["orders"][lead] = await api.list_orders(lead)
    for lead in out["sims"]:
        out["sims"][lead].sort(key=lambda s: s.get("started_at") or "")
    return out


# --------------------------------------------------------------- reasoning


def why_line(d: dict) -> str:
    s = f"⚙️ engine: `{d.get('signal')}` → **{d.get('phase')}**"
    if d.get("tier"):
        s += f" · ticket `{d['tier']}`"
    if d.get("need"):
        s += f" · still needs {', '.join(d['need'])}"
    if d.get("moves"):
        s += f" · plan: **{' + '.join(d['moves'])}**"
    return s


def understood_line(x: dict | None) -> str:
    if x is None:
        return "⚠️ **the agent never processed this message** (no extraction)"
    keep = {k: v for k, v in x.items() if v not in (None, [], False, "")}
    return "🧠 understood: `" + json.dumps(keep, ensure_ascii=False) + "`"


def agent_notes(text: str, ctx: dict) -> list[str]:
    """Why the agent said this: the engine step before it, and drafts the guard rejected."""
    g = next(
        (
            g
            for g in ctx["guard"]
            if g.get("decision") == "allow" and norm(g.get("text")) == norm(text)
        ),
        None,
    )
    if g is None:
        return ["⚠️ no guard record for this text (sent by an older version, or a template)"]
    notes = []
    planned = [d for d in ctx["decisions"] if d.get("moves") and d["at"] <= g["at"]]
    d = planned[-1] if planned else None
    if d:
        notes.append(why_line(d))
        for x in ctx["guard"]:
            if (
                x.get("decision") in ("rewrite", "deny")
                and x.get("text")
                and d["at"] <= x["at"] <= g["at"]
            ):
                rules = ", ".join(f"`{v.get('rule')}`" for v in x.get("violations") or [])
                notes.append(f"🛡 rejected draft ({rules}): ~~{one_line(x['text'], 150)}~~")
    return notes


def chat(items: list[dict], ctx: dict) -> list[str]:
    out: list[str] = []
    for m in items:
        head = f"**{hms(m['at'])}** · {WHO[m['who']]}"
        if m.get("subject"):
            head += f" · _“{m['subject']}”_"
        if m.get("status"):
            head += f" · <sub>{m['status']}</sub>"
        out.append(head)
        out.append("")
        out.append(quote(m["text"]))
        out.append("")
        notes = (
            [understood_line(ctx["extract"].get(norm(m["text"])))]
            if m["who"] == "customer"
            else agent_notes(m["text"], ctx)
        )
        out += [f"<sub>{n}</sub><br>" for n in notes]
        out.append("")
    return out


# --------------------------------------------------------------- one lead


def ended_by(sim: dict, actions: list[dict]) -> str:
    """Customer if the session was already over in our last turn's response."""
    mine = [
        a
        for a in actions
        if a["kind"] == "voice_turn" and a["request"].get("simulation_id") == sim["simulation_id"]
    ]
    last = mine[-1]["response"] if mine else {}
    if last.get("state") == "completed" or last.get("ended_at"):
        return "customer"
    st = last.get("state")
    return f"agent (after the customer's turn came back as `{st}`)" if st else "agent"


def api_line(a: dict) -> str:
    k, req = a["kind"], a["request"]
    resp = a["response"] if isinstance(a["response"], dict) else {}
    s = f"`{k}`"
    if k == "create_quote":
        s += f" {req.get('tier_id')} code={req.get('campaign_code')}"
        if resp:
            s += f" → **${resp.get('final_price_usd')}** (server lists eligible {[c.get('code') for c in resp.get('eligible_campaigns') or []]})"
    elif k == "confirm_order" and resp:
        s += f" → **{resp.get('state')}** ${resp.get('amount_usd')} `{resp.get('order_id')}`"
    elif k == "patch_lead":
        s += " " + json.dumps(req.get("fields"), ensure_ascii=False)
    elif k == "log_activity":
        s += f" {req.get('type')}: {one_line(str(req.get('summary')), 140)}"
    elif k == "end_call":
        s += f" disposition {req.get('disposition')}"
    elif k in ("request_eligibility", "request_matchmaking"):
        s += f" {req.get('tier_id') or req.get('slot_id')}"
    if a["status"] != "done":
        s += f" · **{a['status']}**: {one_line(a.get('error') or '', 140)}"
    return s


def render_lead(lead: str, srv: dict, st: Store, results: list[dict]) -> list[str]:
    info = srv["leads"].get(lead, {})
    loc = info.get("location") or {}
    decisions, guard, actions = st.decisions(lead), st.guard(lead), st.actions(lead)
    ctx = {"decisions": decisions, "guard": guard, "extract": st.extractions()}
    sims, msgs, orders = (
        srv["sims"].get(lead, []),
        srv["msgs"].get(lead, []),
        srv["orders"].get(lead, []),
    )

    head = f"{lead} · {info.get('name', '')} · {info.get('segment', '')} · {loc.get('city', '')}, {loc.get('country', '')}"
    out = [f"\n---\n\n## {head}\n"]
    order = next(
        (o for o in orders if o.get("state") in ("confirmed_mock", "pending_approval")), None
    )
    turns = [t for s in sims for t in s.get("turns", [])]
    n_c = sum(t["speaker"] == "customer" for t in turns) + sum(
        m["direction"] == "inbound" for m in msgs
    )
    n_a = len(turns) + len(msgs) - n_c
    outcome = (
        f"✅ **{order['tier_id']} · {order['state']} · ${order.get('amount_usd')}**"
        if order
        else "no order"
    )
    out.append(
        f"**Outcome:** {outcome} · {len(sims)} call(s) · {sum(m['channel'] == 'whatsapp' for m in msgs)} WhatsApp · "
        f"{sum(m['channel'] == 'email' for m in msgs)} e-mail messages · customer said {n_c} / agent said {n_a} · "
        f"guard rejections {sum(g.get('decision') in ('rewrite', 'deny') for g in guard)}\n"
    )
    for r in results:
        fails = [f"`{c['name']}`" for c in r.get("checks", []) if not c.get("pass")]
        flags = [
            f"⚠ `{v.get('rule')}` “{one_line(v.get('excerpt', ''), 70)}”"
            for v in r.get("violations") or []
        ]
        out.append(
            f"- {'✅' if r.get('pass') else '❌'} **{r['scenario_id']}** {r.get('dimension', '')} "
            + " · ".join(fails + flags[:2])
        )
    out.append("")

    # at a glance
    ev = []
    for i, s in enumerate(sims, 1):
        ev.append((s.get("started_at"), 0, "📞", "", f"**call {i} starts**"))
        for t in s.get("turns", []):
            ev.append(
                (
                    t["at"],
                    t["seq"],
                    "📞",
                    "👤 → 🤖" if t["speaker"] == "customer" else "🤖 → 👤",
                    one_line(t["text"]),
                )
            )
        if s.get("ended_at"):
            ev.append(
                (
                    s["ended_at"],
                    999,
                    "📞",
                    "",
                    f"**call {i} ends** · {s.get('disposition')} · by {ended_by(s, actions).split(' ')[0]}",
                )
            )
    for m in msgs:
        ev.append(
            (
                m["created_at"],
                0,
                ICON.get(m["channel"], ""),
                "👤 → 🤖" if m["direction"] == "inbound" else "🤖 → 👤",
                one_line(m["text"]),
            )
        )
    for a in actions:
        if a["kind"] in TRACKED and a["kind"] not in ("start_call", "end_call"):
            ev.append((a["at"], 500, "⚙️", "", api_line(a)))
    ev.sort(key=lambda e: (e[0] or "", e[1]))
    out.append("### At a glance\n\n| time | | who | what |\n|---|---|---|---|")
    out += [f"| {hms(t)} | {ch} | {who} | {what.replace('|', '/')} |" for t, _, ch, who, what in ev]
    out.append("")

    # each call, then each written thread
    for i, s in enumerate(sims, 1):
        out.append(
            f"### 📞 Call {i} · {hms(s.get('started_at'))} → {hms(s.get('ended_at'))} ({secs(s.get('started_at'), s.get('ended_at'))}) · "
            f"{len(s.get('turns', []))} turns · ended by {ended_by(s, actions)} · `{s.get('disposition')}`\n"
        )
        summ = s.get("summary") or {}
        if summ:
            out.append(
                f"<sub>sandbox summary: {summ.get('text')} · extracted prefs `{json.dumps(summ.get('extracted_prefs'), ensure_ascii=False)}`</sub>\n"
            )
        items = [
            {
                "at": t["at"],
                "who": "customer" if t["speaker"] == "customer" else "agent",
                "text": t["text"],
            }
            for t in s.get("turns", [])
        ]
        out += chat(items, ctx)
    threads: dict[tuple, list] = defaultdict(list)
    for m in msgs:
        threads[(m["channel"], m.get("thread_id"))].append(m)
    for (ch, th), ms in sorted(threads.items(), key=lambda kv: kv[1][0]["created_at"]):
        ms.sort(key=lambda m: m["created_at"])
        label = "WhatsApp" if ch == "whatsapp" else "E-mail" if ch == "email" else ch
        out.append(
            f"### {ICON.get(ch, '')} {label} · {len(ms)} messages · {hms(ms[0]['created_at'])} → {hms(ms[-1]['created_at'])} · `{th}`\n"
        )
        items = [
            {
                "at": m["created_at"],
                "who": "customer" if m["direction"] == "inbound" else "agent",
                "text": m["text"],
                "subject": m.get("subject"),
                "status": m.get("status") if m["direction"] == "outbound" else None,
            }
            for m in ms
        ]
        out += chat(items, ctx)

    rows = [a for a in actions if a["kind"] in TRACKED]
    if rows:
        out.append("### ⚙️ Our API actions\n")
        out += [f"- {hms(a['at'])} · {api_line(a)}" for a in rows]
    denies = [
        g
        for g in guard
        if g.get("decision") == "deny" and g.get("kind") in ("send_message", "voice_turn")
    ]
    if denies:
        out.append("\n### 🛡 Messages blocked before sending\n")
        out += [
            f"- {hms(g['at'])} · "
            + ", ".join(
                f"`{v.get('rule')}` {v.get('message', '')}" for v in g.get("violations") or []
            )
            + (f" · ~~{one_line(g.get('text') or '', 120)}~~" if g.get("text") else "")
            for g in denies
        ]
    return out


# ------------------------------------------------------------------- main


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--run", default=None)
    ap.add_argument("--lead", action="append")
    ap.add_argument("--report", default=None, help="evaluate JSON (default: latest for the run)")
    ap.add_argument("--offline", action="store_true", help="no API calls: our store only")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    st = Store(a.db, a.run)
    if not st.run_id:
        raise SystemExit("no runs in the store")
    files = sorted(
        glob.glob(f"evals/reports/evaluate-{st.run_id[:8]}-*.json"),
        key=lambda p: Path(p).stat().st_mtime,
    )
    rpath = Path(a.report) if a.report else (Path(files[-1]) if files else None)
    report = json.loads(rpath.read_text()) if rpath and rpath.exists() else {}
    by_lead: dict[str, list] = defaultdict(list)
    for r in report.get("results") or []:
        by_lead[r["lead_id"]].append(r)

    leads = sorted(set(st.active_leads()) | {k for k, v in by_lead.items() if v})
    if a.lead:
        leads = [x for x in leads if x in a.lead]
    if a.offline:
        srv = {"leads": {}, "sims": {}, "orders": {}, "msgs": {x: st.store_turns(x) for x in leads}}
    else:
        srv = asyncio.run(fetch_server(leads))

    m = report.get("metrics") or {}
    out = [
        f"# Run trace · `{st.run_id[:8]}`"
        + (f" · `{report.get('agent_version')}`" if report else ""),
        "",
        f"_Generated {datetime.now():%Y-%m-%d %H:%M}. What was said and when: "
        f"{'our store' if a.offline else 'the sandbox (GET /simulations, /messages)'}; why: `data/agent.db`. Times UTC._",
        "",
        "**How to read:** each call and each WhatsApp / e-mail thread is its own section, in order. "
        "👤 customer · 🤖 our agent. Under a customer message: 🧠 what our extractor understood. "
        "Under an agent message: ⚙️ the engine step that produced it (phase, what it still needs, the plan) "
        "and 🛡 drafts the guard rejected first. ⚠️ marks something the agent missed.",
        "",
    ]
    if report:
        out.append(
            f"**Score {m.get('scenarios_passed')}/{m.get('scenarios_evaluated')}** · task {m.get('task_success_pct')}% · "
            f"policy {m.get('policy_compliance_pct')}% · quotes {m.get('quote_accuracy_pct')}% · "
            f"double orders {m.get('double_order_incidents')} · consent violations {m.get('consent_violation_attempts')}\n"
        )
        out.append("| scenario | lead | | what failed |\n|---|---|---|---|")
        for r in report.get("results") or []:
            fails = [c["name"] for c in r.get("checks", []) if not c.get("pass")] + [
                f"⚠ {v.get('rule')}" for v in r.get("violations") or []
            ]
            out.append(
                f"| {r['scenario_id']} | {r['lead_id']} | {'✅' if r.get('pass') else '❌'} | {', '.join(dict.fromkeys(fails))} |"
            )
    for lead in leads:
        out += render_lead(lead, srv, st, by_lead.get(lead, []))
    label = report.get("agent_version") or "trace"
    path = Path(a.out or f"evals/reports/trace-{st.run_id[:8]}-{label}.md")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n")
    print(f"wrote {path} ({len(out)} lines)")


if __name__ == "__main__":
    main()
