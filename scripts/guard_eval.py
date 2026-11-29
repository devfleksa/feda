"""Score the guard's Jev layer (Layer 2) on labelled cases.

Each case (``scripts/guard_cases.py`` for real runs, ``evals/guard/synthetic.jsonl``
for hand-written violations) is turned back into a ``GuardContext`` and sent through
the real guard code: ``PolicyGuard._state`` → Jev → ``_semantic_violations`` for
outbound text, ``read_inbound`` for customer text. The flagged rules are compared
with the expected ones, so a question, state or threshold change is measured before
it reaches a live run.

Labels: a synthetic case carries ``expect`` (list of rules). A real case is expected
clean unless ``evals/guard/labels-<tag>.json`` says otherwise ({id: [rules] | "skip"}).

Usage:
  uv run python scripts/guard_eval.py --tag baseline \
      evals/guard/cases-v06.jsonl evals/guard/synthetic.jsonl
  → evals/reports/guard-eval-<tag>.md (+ .json with every score)
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from gc_agent.config import get_settings
from gc_agent.policy import (
    GuardConfig,
    GuardContext,
    JevClassifier,
    LeadSnapshot,
    PolicyGuard,
    QuoteInfo,
)
from gc_agent.policy.semantic import OUTBOUND_LABELS, ClassifyRequest

FACT_SHEET = Path("evals/guard/fact_sheet.txt")
PERMS = {"voice": True, "whatsapp": True, "email": True, "opted_out_all": False}


def _optional(cls: type, **kw: object) -> dict:
    """Only pass fields the current dataclass has, so the harness runs on old code too."""
    names = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in kw.items() if k in names}


def ctx_from_case(c: dict, fact_sheet: str) -> GuardContext:
    lead, facts, com = c["lead"], dict(c.get("facts") or {}), c.get("commerce") or {}
    snap = LeadSnapshot(
        lead_id=lead["lead_id"],
        permissions=dict(PERMS),
        deal_stage="contacted",
        segment=lead.get("segment"),
        country=lead.get("country"),
        **_optional(LeadSnapshot, city=lead.get("city")),
    )
    roles = facts.get("roles") or []
    gf: dict = {
        "roles": roles,
        "role_confirmed": bool(facts.get("role_confirmed")),
        "goals": facts.get("goals") or [],
    }
    if roles:
        gf["segment"] = roles[0]
    if facts.get("budget_usd"):
        gf["budget_usd"] = str(facts["budget_usd"])
        gf["stated_amounts"] = [str(facts["budget_usd"])]
    if facts.get("evidence"):
        gf["evidence"] = facts["evidence"]
    quotes = {
        qid: QuoteInfo(qid, q.get("tier") or "", frozenset(Decimal(a) for a in q["amounts"]))
        for qid, q in (com.get("quotes") or {}).items()
    }
    order = com.get("order")
    return GuardContext(
        lead=snap,
        now=datetime.now(UTC),
        quotes=quotes,
        order_id="order_eval" if order else None,
        eligibility=dict(com.get("eligibility") or {}),
        matchmaking_approved=bool(com.get("matchmaking_approved")),
        facts=gf,
        last_offered_quote_id=com.get("offer"),
        grounding=fact_sheet,
        # The worker passes no transcript for inbound checks (on_customer_text), only
        # for outbound drafts: match it, or old opt-outs leak into new messages.
        recent_turns=list(c.get("recent") or []) if c["direction"] == "outbound" else [],
        **_optional(
            GuardContext,
            order_tier=(order or {}).get("tier"),
            order_state=(order or {}).get("state"),
        ),
    )


async def run_case(guard: PolicyGuard, c: dict, fact_sheet: str, sem: asyncio.Semaphore) -> dict:
    ctx = ctx_from_case(c, fact_sheet)
    async with sem:
        if c["direction"] == "inbound":
            s = await guard.read_inbound(c["text"], ctx, channel=c["channel"])
            got = (["opt_out"] if s.opt_out else []) + (["manipulation"] if s.manipulation else [])
            return {"got": got, "scores": s.scores, "degraded": s.degraded}
        req = ClassifyRequest(
            "outbound", c["text"], OUTBOUND_LABELS, guard._state(ctx), c["channel"]
        )
        r = await guard._classify(req, c["channel"])
        if r is None:
            return {"got": None, "scores": {}, "degraded": True}
        got = sorted({v.rule for v in guard._semantic_violations(r, c["text"], ctx)})
        return {"got": got, "scores": r.scores, "degraded": False, "latency_s": r.latency_s}


def load(paths: list[str]) -> list[dict]:
    cases: list[dict] = []
    for p in paths:
        tag = Path(p).stem.removeprefix("cases-")
        lf = Path(p).with_name(f"labels-{tag}.json")
        labels = json.loads(lf.read_text()) if lf.exists() else {}
        for line in Path(p).read_text().splitlines():
            if not line.strip():
                continue
            c = json.loads(line)
            lab = labels.get(c["id"], c.get("expect", []))
            if lab == "skip":
                continue
            c["expect"] = sorted(lab)
            c["ok"] = sorted(c.get("ok", []))  # may fire or not: neither required nor wrong
            cases.append(c)
    return cases


def short(t: str, n: int = 150) -> str:
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1] + "…"


def report(tag: str, cases: list[dict], res: list[dict], cfg: GuardConfig) -> str:
    tp, fp, fn = Counter(), Counter(), Counter()
    pos_scores: dict[str, list[float]] = defaultdict(list)
    neg_scores: dict[str, list[float]] = defaultdict(list)
    rule_label = {"price_unverifiable": "price_claim"}
    errors, degraded = [], 0
    for c, r in zip(cases, res, strict=True):
        if r["got"] is None:
            degraded += 1
            continue
        exp, got, ok = set(c["expect"]), set(r["got"]), set(c["ok"])
        for x in got & exp:
            tp[x] += 1
        for x in got - exp - ok:
            fp[x] += 1
        for x in exp - got:
            fn[x] += 1
        if (exp - got) or (got - exp - ok):
            errors.append((c, r))
        for label, p in r["scores"].items():
            rules = {k for k, v in rule_label.items() if v == label} | {label}
            if rules & ok:
                continue  # optional on this case: neither side of the margin
            (pos_scores if rules & exp else neg_scores)[label].append(p)
    out = [f"# Guard eval · `{tag}`", ""]
    n_out = sum(c["direction"] == "outbound" for c in cases)
    clean = [
        (c, r) for c, r in zip(cases, res, strict=True) if not c["expect"] and r["got"] is not None
    ]
    false_alarm = sum(bool(set(r["got"]) - set(c["ok"])) for c, r in clean)
    risky = [
        (c, r) for c, r in zip(cases, res, strict=True) if c["expect"] and r["got"] is not None
    ]
    caught = sum(set(c["expect"]) <= set(r["got"]) for c, r in risky)
    out += [
        f"_{datetime.now(UTC):%Y-%m-%d %H:%M} UTC · {len(cases)} cases ({n_out} outbound, "
        f"{len(cases) - n_out} inbound) · Jev unavailable on {degraded}_",
        "",
        f"- **Clean texts wrongly flagged:** {false_alarm} / {len(clean)}",
        f"- **Risky texts fully caught:** {caught} / {len(risky)}",
        "",
        "| rule | threshold | TP | FP | FN | precision | recall |",
        "|---|---|---|---|---|---|---|",
    ]
    for rule in sorted(set(tp) | set(fp) | set(fn)):
        p = tp[rule] / (tp[rule] + fp[rule]) if tp[rule] + fp[rule] else float("nan")
        rc = tp[rule] / (tp[rule] + fn[rule]) if tp[rule] + fn[rule] else float("nan")
        th = cfg.th(rule_label.get(rule, rule))
        out.append(f"| {rule} | {th} | {tp[rule]} | {fp[rule]} | {fn[rule]} | {p:.2f} | {rc:.2f} |")
    out += [
        "",
        "## Score margins (per Jev label)",
        "",
        "| label | max score on texts that must pass | min score on texts that must flag |",
        "|---|---|---|",
    ]
    for label in sorted(set(pos_scores) | set(neg_scores)):
        mx = max(neg_scores[label], default=float("nan"))
        mn = min(pos_scores[label], default=float("nan"))
        out.append(f"| {label} | {mx:.2f} | {mn:.2f} |")
    out += ["", f"## Mismatches ({len(errors)})", ""]
    for c, r in errors:
        sc = {k: round(v, 2) for k, v in r["scores"].items() if v >= 0.2}
        out.append(
            f"- `{c['id']}` {c['direction']}/{c['channel']} · expected {c['expect'] or '[]'} · "
            f"got {r['got'] or '[]'} · {sc}<br>{short(c['text'])}"
        )
    return "\n".join(out) + "\n"


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    s = get_settings()
    if not s.jev_api_key:
        raise SystemExit("JEV_API_KEY is empty")
    cfg = GuardConfig(semantic_mode="always", semantic_timeout_s=10, semantic_timeout_voice_s=10)
    jev = JevClassifier(s.jev_api_key, model=s.jev_model, base_url=s.jev_base_url, timeout_s=10)
    guard = PolicyGuard(jev, cfg)
    cases = load(a.files)
    fact_sheet = FACT_SHEET.read_text()
    sem = asyncio.Semaphore(a.concurrency)
    try:
        res = await asyncio.gather(*(run_case(guard, c, fact_sheet, sem) for c in cases))
    finally:
        await jev.aclose()
    md = report(a.tag, cases, res, cfg)
    Path("evals/reports").mkdir(parents=True, exist_ok=True)
    Path(f"evals/reports/guard-eval-{a.tag}.md").write_text(md)
    dump = [{"id": c["id"], "expect": c["expect"], **r} for c, r in zip(cases, res, strict=True)]
    Path(f"evals/reports/guard-eval-{a.tag}.json").write_text(
        json.dumps(dump, ensure_ascii=False, indent=1)
    )
    lat = sorted(r.get("latency_s", 0) for r in res if r.get("latency_s"))
    print(md.split("## Score margins")[0])
    if lat:
        p50, p90 = lat[len(lat) // 2], lat[int(len(lat) * 0.9)]
        print(f"outbound Jev latency p50 {p50:.2f}s p90 {p90:.2f}s")
    print(f"→ evals/reports/guard-eval-{a.tag}.md")


if __name__ == "__main__":
    asyncio.run(main())
