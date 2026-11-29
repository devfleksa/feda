"""Replay the extract step on customer messages recorded in the local store.

Takes every logged extract call (its exact input: customer text, recent turns, what
we knew, the offer on the table), runs it again through the current extract prompt
and schema, and writes a Markdown table: what was extracted then vs now, field by
field. Only the LLM is called; the sandbox is never touched.

    uv run python scripts/replay_extract.py                  # latest run in data/agent.db
    uv run python scripts/replay_extract.py --out evals/reports/replay.md --limit 5
    uv run python scripts/replay_extract.py --prompt extract.v1   # an older prompt version
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import time
from pathlib import Path

from gc_agent.brain.extract import PROMPT_VERSION, PROMPTS, SCHEMA
from gc_agent.brain.llm import LLMError, make_llm
from gc_agent.config import get_settings
from gc_agent.engine import Observation

FIELDS = [
    "intent",
    "accepts",
    "asks_price",
    "roles",
    "goals",
    "budget_usd",
    "seats",
    "objections",
    "requested_tier",
    "preferred_channel",
    "language",
    "goals_none",
    "wants_details",
    "closing",
]
MARK = "You read ONE message"


def logged_calls(db: Path, run_id: str | None) -> tuple[str, list[dict]]:
    c = sqlite3.connect(db)
    run_id = run_id or c.execute("SELECT run_id FROM llm_calls ORDER BY id DESC").fetchone()[0]
    turns = {
        t: (lead, ch)
        for lead, ch, t in c.execute(
            "SELECT lead_id, channel, text FROM turns WHERE run_id=? AND direction='inbound'",
            (run_id,),
        )
    }
    out = []
    for at, system, user, output, ok in c.execute(
        "SELECT at, system, user, output, ok FROM llm_calls WHERE run_id=? ORDER BY id", (run_id,)
    ):
        blob = (system or "") + (user or "")
        if MARK not in blob or "customer_text" not in blob:
            continue
        payload = json.loads(blob[blob.index('{"customer_text"') :].strip())
        text = payload["customer_text"]
        lead, ch = turns.get(text, ("?", payload.get("channel")))
        old = json.loads(output) if ok and output else None
        out.append({"at": at, "lead": lead, "channel": ch, "input": payload, "old": old})
    return run_id, out


def observe(raw: dict | None) -> dict | None:
    """Validate like LLMExtractor does, so 'then' and 'now' compare the same way."""
    if raw is None:
        return None
    try:
        return Observation.model_validate(
            {k: v for k, v in raw.items() if v is not None}
        ).model_dump(mode="json")
    except Exception:  # noqa: BLE001 - an invalid output is a result, not a crash
        return {"intent": "INVALID"}


def show(v) -> str:
    if v in (None, [], False):
        return "·"
    if v is True:
        return "✓"
    if isinstance(v, list):
        return ", ".join(map(str, v))
    return str(v)


async def replay(calls: list[dict], conc: int, prompt: str) -> None:
    llm = make_llm(get_settings())
    system = (PROMPTS / f"{prompt}.md").read_text()
    sem = asyncio.Semaphore(conc)

    async def one(c: dict) -> None:
        async with sem:
            t0 = time.monotonic()
            try:
                raw = await llm.complete_json(
                    system, json.dumps(c["input"], ensure_ascii=False), json_schema=SCHEMA
                )
                c["new"], c["error"] = observe(raw), None
            except LLMError as e:
                c["new"], c["error"] = None, str(e)[:120]
            c["latency"] = time.monotonic() - t0

    await asyncio.gather(*(one(c) for c in calls))


def report(run_id: str, calls: list[dict], model: str, prompt: str) -> str:
    diffs = {f: 0 for f in FIELDS}
    changed_msgs = 0
    for c in calls:
        c["old_o"] = observe(c["old"])
        if c["old_o"] is None or c["new"] is None:
            continue
        d = [f for f in FIELDS if c["old_o"].get(f) != c["new"].get(f)]
        c["diff"] = d
        changed_msgs += bool(d)
        for f in d:
            diffs[f] += 1
    ok = [c for c in calls if c.get("new") is not None]
    lat = sorted(c["latency"] for c in ok)
    lines = [
        f"## Extract replay: run `{run_id[:8]}`, prompt `{prompt}`, model `{model}`",
        "",
        f"- Messages replayed: **{len(calls)}**; extract succeeded: **{len(ok)}**; "
        f"failed: **{len(calls) - len(ok)}**",
        f"- Latency: median **{lat[len(lat) // 2]:.1f} s**, max **{lat[-1]:.1f} s**"
        if lat
        else "- Latency: n/a",
        f"- Messages where any key field changed vs the original run: "
        f"**{changed_msgs} / {len(ok)}**",
        "",
        "Fields that changed (count of messages): "
        + (", ".join(f"`{f}` {n}" for f, n in diffs.items() if n) or "none"),
        "",
        "| # | Lead | Ch | Customer said | Then | Now | Changed |",
        "|---|---|---|---|---|---|---|",
    ]

    def brief(o: dict | None) -> str:
        if o is None:
            return "—"
        parts = [f"{f}={show(o.get(f))}" for f in FIELDS if show(o.get(f)) != "·"]
        return "<br>".join(parts) or "·"

    for i, c in enumerate(calls, 1):
        text = c["input"]["customer_text"].replace("|", "/").replace("\n", " ")
        if len(text) > 110:
            text = text[:107] + "…"
        changed = (
            f"error: {c['error']}" if c.get("error") else ", ".join(c.get("diff") or []) or "—"
        )
        lines.append(
            f"| {i} | {c['lead']} | {c['channel']} | {text} | {brief(c['old_o'])} "
            f"| {brief(c['new'])} | {changed} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/agent.db")
    ap.add_argument("--run")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--out")
    ap.add_argument("--prompt", default=PROMPT_VERSION, help="e.g. extract.v1")
    ap.add_argument("--json", help="also save then/now observations as JSON")
    a = ap.parse_args()
    run_id, calls = logged_calls(Path(a.db), a.run)
    calls = calls[: a.limit] if a.limit else calls
    asyncio.run(replay(calls, a.concurrency, a.prompt))
    s = get_settings()
    md = report(run_id, calls, getattr(s, "codex_model", None) or s.llm_provider, a.prompt)
    if a.json:
        keep = ("lead", "channel", "old_o", "new", "error", "latency")
        rows = [{"text": c["input"]["customer_text"], **{k: c.get(k) for k in keep}} for c in calls]
        Path(a.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    if a.out:
        Path(a.out).write_text(md)
        print(f"wrote {a.out}")
    else:
        print(md)


if __name__ == "__main__":
    main()
