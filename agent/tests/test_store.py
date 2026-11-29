"""Store tests on a temp SQLite file."""

import pytest

from gc_agent.api import ApiError, ApiResponse
from gc_agent.brain.llm import LLMCall
from gc_agent.store import Store, Turn


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "agent.db", run_id="run_A")
    yield s
    s.close()


def ev(n, lead="lead_001", typ="message.received"):
    return {
        "event_id": f"evt_{n}",
        "event_type": typ,
        "lead_id": lead,
        "sequence": n,
        "occurred_at": f"2026-11-28T16:00:{n:02d}Z",
        "payload": {"n": n},
    }


def test_events_dedupe_and_cursor(store):
    new = store.add_events([ev(1), ev(2)], "cur_2")
    assert [e["event_id"] for e in new] == ["evt_1", "evt_2"]
    new = store.add_events([ev(2), ev(3)], "cur_3")  # at-least-once: evt_2 again
    assert [e["event_id"] for e in new] == ["evt_3"]
    assert store.event_cursor == "cur_3"
    assert store.counts()["events"] == 3


def test_events_unprocessed_until_marked(store):
    store.add_events([ev(1), ev(2)], None)
    store.mark_event_processed("evt_1")
    store.mark_event_processed("evt_2", error="boom")  # processed, with error kept
    assert store.unprocessed_events() == []
    store.add_events([ev(3)], None)
    assert [e["event_id"] for e in store.unprocessed_events()] == ["evt_3"]


def test_runs_are_isolated(tmp_path):
    a = Store.open(tmp_path / "x.db", "run_A")
    b = Store.open(tmp_path / "x.db", "run_B")
    a.add_events([ev(1)], "ca")
    assert b.add_events([ev(1)], "cb")  # same event_id in another run is new there
    a.update_lead_memory("lead_001", {"budget_usd": 300})
    assert b.get_lead_memory("lead_001").facts == {}
    assert a.event_cursor == "ca" and b.event_cursor == "cb"


def test_outbox_lifecycle_and_no_double_action(store):
    a = store.begin_action("k1", "confirm", "lead_014", {"quote_id": "q1"})
    assert a.status == "pending" and a.attempts == 1 and not a.done
    store.finish_action("k1", {"order_id": "o1"}, request_id="rid")
    again = store.begin_action("k1", "confirm", "lead_014", {"quote_id": "q1"})
    assert again.done and again.response == {"order_id": "o1"}
    assert again.attempts == 1  # done actions are not re-attempted
    assert store.pending_actions() == []


def test_outbox_crash_leaves_pending_for_retry(store):
    store.begin_action("k2", "message", "lead_001", {"text": "hi"})
    # (crash here: API call result unknown)
    pending = store.pending_actions()
    assert [p.idempotency_key for p in pending] == ["k2"]
    retry = store.begin_action("k2", "message", "lead_001")
    assert retry.attempts == 2
    store.fail_action("k2", "TEAM_BUSY", final=False)
    assert store.get_action("k2").status == "pending"
    store.fail_action("k2", "OPTED_OUT")
    assert store.get_action("k2").status == "failed"
    assert [x.kind for x in store.lead_actions("lead_001", kind="message")] == ["message"]


def test_lead_memory_merge_and_pointers(store):
    m = store.update_lead_memory("lead_014", {"segment": "founder", "budget_usd": 300})
    assert m.facts == {"segment": "founder", "budget_usd": 300}
    m = store.update_lead_memory(
        "lead_014", {"budget_usd": 250, "goal": "investors"}, quote_id="q1"
    )
    assert m.facts == {"segment": "founder", "budget_usd": 250, "goal": "investors"}
    assert m.quote_id == "q1"
    m = store.update_lead_memory("lead_014", {"goal": None}, hold_id="h1")
    assert "goal" not in m.facts and m.quote_id == "q1" and m.hold_id == "h1"
    with pytest.raises(ValueError):
        store.update_lead_memory("lead_014", status="x")


def test_leads_due(store):
    store.update_lead_memory("a", next_action_at="2026-11-28T10:00:00Z")
    store.update_lead_memory("b", next_action_at="2026-11-28T12:00:00Z")
    store.update_lead_memory("c")
    assert store.leads_due("2026-11-28T11:00:00Z") == ["a"]


def test_transcript_cross_channel_and_dedupe(store):
    t = [
        Turn("lead_014", "voice", "out", "Merhaba!", "2026-11-28T10:00:00Z", "sim1:0"),
        Turn("lead_014", "voice", "in", "Budget'ım $300", "2026-11-28T10:00:05Z", "sim1:1"),
        Turn("lead_014", "whatsapp", "out", "Quote attached", "2026-11-28T11:00:00Z", "m1"),
    ]
    assert all(store.add_turn(x) for x in t)
    assert not store.add_turn(t[1])  # same ref_id delivered again
    tr = store.transcript("lead_014")
    assert [x.channel for x in tr] == ["voice", "voice", "whatsapp"]
    assert [x.text for x in store.transcript("lead_014", limit=2)] == [
        "Budget'ım $300",
        "Quote attached",
    ]


def test_logs(store):
    import httpx

    ok = ApiResponse(200, {}, httpx.Headers({}), "rid1", replayed=True)
    err = ApiError(429, "TEAM_BUSY", "busy", request_id="rid2")
    store.log_api_call("GET", "/me", ok, 0.12)
    store.log_api_call("POST", "/quotes", err, 0.3)
    store.log_llm_call(
        LLMCall(
            "m", "json_schema", "s", "u", "{}", 1.2, True, prompt_tokens=5, completion_tokens=2
        ),
        purpose="extract",
    )
    store.add_eval_result("v0.1", "sc_02", "valid_quote", False, {"why": "no quote"})
    c = store.counts()
    assert (c["api_calls"], c["llm_calls"], c["eval_results"]) == (2, 1, 1)
    row = store.conn.execute("SELECT code, replayed FROM api_calls ORDER BY id").fetchall()
    assert [tuple(r) for r in row] == [(None, 1), ("TEAM_BUSY", 0)]


def test_wipe_run_keeps_logs_and_bumps_generation(store):
    store.add_events([ev(1)], "c1")
    store.begin_action("k", "quote", "lead_1")
    store.update_lead_memory("lead_1", {"x": 1})
    store.log_api_call("GET", "/me", None, 0.1)
    assert store.generation == 0
    assert store.wipe_run() == 1 and store.generation == 1
    c = store.counts()
    assert (c["events"], c["actions"], c["lead_memory"], c["api_calls"]) == (0, 0, 0, 1)
    assert store.event_cursor is None


def test_reopen_persists(tmp_path):
    p = tmp_path / "p.db"
    s = Store.open(p, "r")
    s.begin_action("k", "confirm", "l")
    s.close()
    s2 = Store.open(p, "r")
    assert [a.idempotency_key for a in s2.pending_actions()] == ["k"]
    assert s2.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_observations_log(store):
    store.log_observation(
        "lead_001",
        "voice",
        "Bütçem 300 dolar.",
        {"budget_usd": "300", "intent": "info"},
        ref_id="sim_1:2",
        prompt_version="extract.v1",
    )
    store.log_observation("lead_001", "whatsapp", "Yazmayın.", None, source="opt_out")
    store.log_observation("lead_002", "email", "Yes", {"accepts": True, "intent": "accept"})
    a = store.observations("lead_001")
    assert [o["channel"] for o in a] == ["voice", "whatsapp"]
    assert a[0]["obs"]["budget_usd"] == "300" and a[0]["ref_id"] == "sim_1:2"
    assert a[1]["source"] == "opt_out" and a[1]["obs"] is None and a[1]["accepts"] is None
    assert len(store.observations()) == 3 and store.observations("lead_002")[0]["accepts"] == 1
    assert store.counts()["observations"] == 3
