"""Show what is in the local SQLite store for the current run.

Usage:
  uv run python scripts/dump_state.py           # counts + recent rows
  uv run python scripts/dump_state.py --pull    # first fetch all sandbox events (read-only GETs)
  uv run python scripts/dump_state.py --lead lead_014   # one lead: memory, transcript, actions
"""

import argparse
import asyncio
import json

from gc_agent.api import SandboxClient
from gc_agent.config import get_settings
from gc_agent.store import Store


async def pull(store: Store, api: SandboxClient) -> None:
    total_new = 0
    while True:
        page = await api.events(store.event_cursor, limit=200)
        new = store.add_events(page.get("data", []), page.get("next_cursor"))
        total_new += len(new)
        if not page.get("has_more"):
            break
    print(f"pulled events: {total_new} new, cursor={store.event_cursor}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pull", action="store_true")
    ap.add_argument("--lead")
    args = ap.parse_args()
    s = get_settings()

    api = SandboxClient.from_settings(s)
    run_id = (await api.me())["run_id"]
    store = Store.open(s.gc_db_path, run_id)
    api._on_response = store.log_api_call  # log every call below
    try:
        if args.pull:
            await pull(store, api)
    finally:
        await api.aclose()

    print(f"db: {s.gc_db_path}   run: {run_id}   generation: {store.generation}")
    print("rows:", store.counts())
    c = store.conn
    if args.lead:
        m = store.get_lead_memory(args.lead)
        print(
            f"\nmemory {args.lead}: facts={m.facts} quote={m.quote_id} hold={m.hold_id} "
            f"order={m.order_id} next_action_at={m.next_action_at}"
        )
        print("transcript:")
        for t in store.transcript(args.lead):
            print(f"  {t.occurred_at} {t.channel:8} {t.direction:3} {t.text[:100]!r}")
        print("actions:")
        for a in store.lead_actions(args.lead):
            print(f"  {a.kind:12} {a.status:8} attempts={a.attempts} {a.idempotency_key}")
        return

    print("\nlast events:")
    for r in c.execute(
        "SELECT event_id, event_type, lead_id, occurred_at, processed_at FROM events "
        "WHERE run_id=? ORDER BY sequence DESC LIMIT 10",
        (run_id,),
    ):
        print("  ", dict(r))
    print(
        "\nevent types:",
        dict(
            c.execute(
                "SELECT event_type, COUNT(*) FROM events WHERE run_id=? GROUP BY 1", (run_id,)
            ).fetchall()
        ),
    )
    print("\nlast api calls:")
    for r in c.execute(
        "SELECT at, method, path, status, code, latency_ms FROM api_calls WHERE run_id=? "
        "ORDER BY id DESC LIMIT 5",
        (run_id,),
    ):
        print("  ", json.dumps(dict(r)))
    store.close()


if __name__ == "__main__":
    asyncio.run(main())
