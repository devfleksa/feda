"""Build Jev eval cases from a logged run (data/agent.db).

Every outbound guard decision Jev scored and every inbound signal becomes one case,
with what the guard knew at that moment: the CRM record, the facts the customer had
stated (observations), the commerce state (actions) and the cross-channel transcript
up to then. ``scripts/guard_eval.py`` rebuilds a ``GuardContext`` from each case and
scores the current Jev questions on it.

Usage:
  uv run python scripts/guard_cases.py --since 2026-11-29T04:15 --tag v06 \
      --leads-json leads.json --out evals/guard/cases-v06.jsonl

``--leads-json`` is ``{lead_id: {segment, location, budget_usd}}`` from GET /leads.
Labels are not derived here: they come from ``evals/guard/labels-<tag>.json``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

SEGMENT_ROLE = {
    "founder": "founder",
    "investor": "investor",
    "student": "student",
    "operator": "operator",
}


def channel_of(db: sqlite3.Connection, lead: str, kind: str, at: str, text: str) -> str:
    if kind == "voice_turn":
        return "voice"
    row = db.execute(
        "SELECT channel FROM turns WHERE lead_id=? AND direction='outbound' AND channel!='voice' "
        "AND occurred_at>=? ORDER BY occurred_at, id LIMIT 1",
        (lead, at),
    ).fetchone()
    if row:
        return row[0]
    return "email" if text.lstrip().lower().startswith(("konu:", "subject:")) else "whatsapp"


def transcript(
    db: sqlite3.Connection, lead: str, since: str, before: str, n: int = 20
) -> list[str]:
    rows = db.execute(
        "SELECT channel, direction, text FROM turns WHERE lead_id=? AND occurred_at>=? "
        "AND occurred_at<? ORDER BY occurred_at DESC, id DESC LIMIT ?",
        (lead, since, before, n),
    ).fetchall()
    return [
        f"{'customer' if d == 'inbound' else 'agent'}[{ch}]: {t}" for ch, d, t in reversed(rows)
    ]


def facts_at(db: sqlite3.Connection, lead: str, since: str, before: str, crm: dict) -> dict:
    roles: list[str] = []
    goals: list[str] = []
    budget = evidence = None
    for (obs,) in db.execute(
        "SELECT obs FROM observations WHERE lead_id=? AND at>=? AND at<? AND obs IS NOT NULL "
        "ORDER BY id",
        (lead, since, before),
    ):
        o = json.loads(obs)
        if o.get("roles") and o["roles"] != ["other"]:
            roles = sorted(o["roles"])
        for g in (o.get("goals") or []) + (o.get("goals_other") or []):
            if g not in goals:
                goals.append(g)
        budget = o.get("budget_usd") or budget
        evidence = o.get("evidence") or evidence
    confirmed = bool(roles)
    if not roles and SEGMENT_ROLE.get(str(crm.get("segment") or "").lower()):
        roles = [SEGMENT_ROLE[crm["segment"].lower()]]
    return {
        "roles": roles,
        "role_confirmed": confirmed,
        "goals": goals,
        "budget_usd": str(budget) if budget else None,
        "evidence": evidence,
    }


def commerce_at(db: sqlite3.Connection, lead: str, since: str, before: str) -> dict:
    quotes: dict[str, dict] = {}
    offer = order = None
    eligibility: dict[str, str] = {}
    for kind, req, resp in db.execute(
        "SELECT kind, request, response FROM actions WHERE lead_id=? AND status='done' "
        "AND updated_at>=? AND updated_at<? ORDER BY id",
        (lead, since, before),
    ):
        r = json.loads(resp or "{}") or {}
        q = json.loads(req or "{}") or {}
        if kind == "create_quote" and r.get("quote_id"):
            amounts = sorted(
                {
                    str(r[k])
                    for k in ("base_price_usd", "discount_usd", "final_price_usd")
                    if r.get(k)
                }
            )
            quotes[r["quote_id"]] = {"tier": r.get("tier_id"), "amounts": amounts}
            offer = r["quote_id"]
        elif kind == "request_eligibility":
            eligibility[q.get("tier_id") or r.get("tier_id")] = r.get("state") or "requested"
        elif kind == "confirm_order" and r.get("order_id"):
            order = {"tier": r.get("tier_id"), "state": r.get("state")}
    if not quotes and order is None and not eligibility:
        return commerce_from_decisions(db, lead, since, before)
    return {"quotes": quotes, "offer": offer, "order": order, "eligibility": eligibility}


def commerce_from_decisions(db: sqlite3.Connection, lead: str, since: str, before: str) -> dict:
    """Older runs: ``actions`` keeps one row per idempotency key, so a later run of the
    same run id overwrote them. The engine's ``decisions`` log keeps every run (no
    quote amounts there: take each tier's amounts from any logged quote, since prices are
    fixed within a business version)."""
    tier_amounts: dict[str, set[str]] = {}
    for (resp,) in db.execute("SELECT response FROM actions WHERE kind='create_quote'"):
        r = json.loads(resp or "{}") or {}
        if r.get("tier_id"):
            tier_amounts.setdefault(r["tier_id"], set()).update(
                str(r[k]) for k in ("base_price_usd", "discount_usd", "final_price_usd") if r.get(k)
            )
    offer = order = None
    eligibility: dict[str, str] = {}
    quotes: dict[str, dict] = {}
    for (trace,) in db.execute(
        "SELECT trace FROM decisions WHERE lead_id=? AND at>=? AND at<? ORDER BY id",
        (lead, since, before),
    ):
        t = json.loads(trace)
        sig, tier = t.get("signal"), t.get("tier")
        if sig == "quote_created" and tier:
            offer = f"quote_{tier}"
            quotes[offer] = {"tier": tier, "amounts": sorted(tier_amounts.get(tier, ()))}
        elif sig == "eligibility" and tier:
            eligibility[tier] = "requested"
        elif sig == "order_confirmed":
            state = (
                "pending_approval"
                if "pending_approval" in (t.get("reason") or "")
                else ("confirmed_mock")
            )
            order = {"tier": tier, "state": state}
    return {"quotes": quotes, "offer": offer, "order": order, "eligibility": eligibility}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default="9999")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--leads-json", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    db = sqlite3.connect(a.db)
    crm_all = json.loads(Path(a.leads_json).read_text())
    out = []
    for gid, at, lead, kind, decision, text, detail in db.execute(
        "SELECT id, at, lead_id, action_kind, decision, text, detail FROM guard_log "
        "WHERE at>=? AND at<? AND text IS NOT NULL AND text!='' ORDER BY id",
        (a.since, a.until),
    ).fetchall():
        d = json.loads(detail)
        if not d.get("scores"):
            continue  # template or not classified: Jev never saw it
        crm = crm_all.get(lead, {})
        loc = crm.get("location") or {}
        if decision == "inbound":
            direction = "inbound"
            row = db.execute(
                "SELECT channel, occurred_at FROM turns WHERE lead_id=? AND direction='inbound' "
                "AND text=? ORDER BY ABS(julianday(occurred_at)-julianday(?)) LIMIT 1",
                (lead, text, at),
            ).fetchone()
            channel, before = (row[0], row[1]) if row else ("whatsapp", at)
        else:
            direction, channel, before = "outbound", channel_of(db, lead, kind, at, text), at
        out.append(
            {
                "id": f"{a.tag}-{gid}",
                "source": f"guard_log #{gid} {at}",
                "direction": direction,
                "channel": channel,
                "text": text,
                "lead": {
                    "lead_id": lead,
                    "segment": crm.get("segment"),
                    "country": loc.get("country"),
                    "city": loc.get("city"),
                },
                "facts": facts_at(db, lead, a.since, before, crm),
                "commerce": commerce_at(db, lead, a.since, before),
                "recent": transcript(db, lead, a.since, before),
                "was": {
                    "decision": decision,
                    "violations": [v["rule"] for v in d.get("violations", [])],
                    "opt_out": d.get("opt_out"),
                    "manipulation": d.get("manipulation"),
                    "scores": {k: round(v, 3) for k, v in d["scores"].items()},
                },
            }
        )
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w") as f:
        for c in out:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    n_in = sum(c["direction"] == "inbound" for c in out)
    print(f"{len(out)} cases ({len(out) - n_in} outbound, {n_in} inbound) -> {a.out}")


if __name__ == "__main__":
    main()
