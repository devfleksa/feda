"""SandboxClient tests against an in-process fake transport (no network, no key)."""

import asyncio
import json

import httpx
import pytest

from gc_agent.api import ApiError, SandboxClient, idem_key


def run(coro):
    return asyncio.run(coro)


def make_client(handler, **kw):
    sleeps: list[float] = []

    async def fake_sleep(s: float) -> None:
        sleeps.append(s)

    client = SandboxClient(
        "sbx_team_test",
        "https://sandbox.test/api/v1",
        transport=httpx.MockTransport(handler),
        sleep=fake_sleep,
        **kw,
    )
    return client, sleeps


def err(status, code, retryable=False, headers=None):
    body = {
        "error": {
            "code": code,
            "message": code.lower(),
            "request_id": "rid",
            "retryable": retryable,
        }
    }
    return httpx.Response(status, json=body, headers=headers or {})


# ------------------------------------------------------------------ idem_key


def test_idem_key_is_deterministic_and_valid():
    a = idem_key("confirm", "lead_014", "q_1")
    assert a == idem_key("confirm", "lead_014", "q_1")
    assert a != idem_key("confirm", "lead_014", "q_2")
    assert a.startswith("gc-confirm-")
    assert len(a) <= 255 and " " not in a and a.isascii()


def test_idem_key_part_boundaries_matter():
    assert idem_key("a", "bc") != idem_key("ab", "c")


# ------------------------------------------------------------------ basics


def test_auth_header_and_json():
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"team": "t1"}, headers={"x-request-id": "r1"})

    client, _ = make_client(handler)
    assert run(client.me()) == {"team": "t1"}
    assert seen["auth"] == "Bearer sbx_team_test"
    assert seen["url"] == "https://sandbox.test/api/v1/me"


def test_none_fields_are_not_sent():
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        seen["key"] = req.headers.get("idempotency-key")
        return httpx.Response(201, json={"id": "q_1"})

    client, _ = make_client(handler)
    run(client.create_quote("lead_014", "founder", key="k1", campaign_code="EARLY20"))
    assert seen["body"] == {"lead_id": "lead_014", "tier_id": "founder", "campaign_code": "EARLY20"}
    assert seen["key"] == "k1"


def test_error_is_parsed():
    client, sleeps = make_client(lambda r: err(422, "DISCOUNT_NOT_COMBINABLE"))
    with pytest.raises(ApiError) as e:
        run(client.create_quote("l", "t", key="k", campaign_code=["A", "B"]))
    assert e.value.status == 422
    assert e.value.code == "DISCOUNT_NOT_COMBINABLE"
    assert e.value.request_id == "rid"
    assert sleeps == []  # 4xx business errors are not retried


def test_invalid_idempotency_key_rejected_locally():
    client, _ = make_client(lambda r: httpx.Response(200, json={}))
    with pytest.raises(ValueError):
        run(client.create_hold("q", key="has space"))


# ------------------------------------------------------------------ retries


def test_429_retries_with_retry_after_and_same_key():
    keys: list[str] = []

    def handler(req: httpx.Request):
        keys.append(req.headers["idempotency-key"])
        if len(keys) < 3:
            return err(429, "TEAM_BUSY", True, {"retry-after": "2"})
        return httpx.Response(200, json={"id": "ord_1"}, headers={"idempotent-replayed": "true"})

    client, sleeps = make_client(handler)
    out = run(client.confirm_order("q1", "h1", key="gc-confirm-x"))
    assert out == {"id": "ord_1"}
    assert keys == ["gc-confirm-x"] * 3
    assert sleeps == [2.0, 2.0]


def test_idempotency_in_progress_is_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return (
            err(409, "IDEMPOTENCY_IN_PROGRESS") if len(calls) == 1 else httpx.Response(200, json={})
        )

    client, sleeps = make_client(handler)
    run(client.confirm_order("q", "h", key="k"))
    assert len(calls) == 2 and len(sleeps) == 1


def test_gives_up_after_max_attempts():
    client, sleeps = make_client(lambda r: err(503, "TEMPORARILY_OVERLOADED", True), max_attempts=3)
    with pytest.raises(ApiError) as e:
        run(client.me())
    assert e.value.attempts == 3 and len(sleeps) == 2


def test_network_error_retried_for_keyed_write():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("boom")
        return httpx.Response(202, json={"status": "queued"})

    client, _ = make_client(handler)
    out = run(client.send_message("lead_1", "whatsapp", "hi", key="k"))
    assert out["status"] == "queued" and len(calls) == 2


def test_network_error_not_retried_for_keyless_post():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadTimeout("boom")

    client, _ = make_client(handler)
    with pytest.raises(ApiError) as e:
        run(client.simulation_turn("sim_1", "hello"))  # no key → could double-post
    assert e.value.code == "NETWORK_ERROR" and len(calls) == 1


def test_412_not_retried_and_if_match_sent():
    seen = {}

    def handler(req):
        seen["if_match"] = req.headers.get("if-match")
        return err(412, "PRECONDITION_FAILED")

    client, sleeps = make_client(handler)
    with pytest.raises(ApiError) as e:
        run(client.update_lead("lead_1", {"budget_usd": 300}, if_match='"v1"'))
    assert e.value.status == 412 and seen["if_match"] == '"v1"' and sleeps == []


# ------------------------------------------------------------------ pagination / misc


def test_paginate_follows_cursor():
    def handler(req: httpx.Request):
        cursor = req.url.params.get("cursor")
        if cursor is None:
            return httpx.Response(
                200, json={"data": [{"id": 1}], "next_cursor": "c2", "has_more": True}
            )
        assert cursor == "c2"
        return httpx.Response(
            200, json={"data": [{"id": 2}], "next_cursor": None, "has_more": False}
        )

    client, _ = make_client(handler)
    assert [x["id"] for x in run(client.list_leads(market="DE"))] == [1, 2]


def test_events_joins_types_and_records_headers():
    seen = {}

    def handler(req: httpx.Request):
        seen["types"] = req.url.params.get("types")
        return httpx.Response(
            200,
            json={"data": [], "next_cursor": "e5", "has_more": False, "poll_after_ms": 1000},
            headers={"x-ratelimit-remaining": "99", "x-business-version": "bv3"},
        )

    client, _ = make_client(handler)
    page = run(client.events("e4", types=["message.received", "simulation.ended"]))
    assert page["poll_after_ms"] == 1000
    assert seen["types"] == "message.received,simulation.ended"
    assert client.last_rate_limit == {"x-ratelimit-remaining": "99"}
    assert client.last_business_version == "bv3"


def test_get_lead_with_etag():
    client, _ = make_client(
        lambda r: httpx.Response(200, json={"id": "lead_1"}, headers={"etag": '"v7"'})
    )
    lead, etag = run(client.get_lead_with_etag("lead_1"))
    assert lead["id"] == "lead_1" and etag == '"v7"'


def test_message_length_guard():
    client, _ = make_client(lambda r: httpx.Response(202, json={}))
    with pytest.raises(ValueError):
        run(client.send_message("l", "email", "x" * 4001, key="k"))


def test_on_response_hook_called_and_failure_isolated():
    seen = []

    def hook(method, path, result, elapsed):
        seen.append((method, path, getattr(result, "status", None)))
        raise RuntimeError("hook bug")

    client, _ = make_client(lambda r: httpx.Response(200, json={}), on_response=hook)
    run(client.tickets())
    assert seen == [("GET", "/tickets", 200)]


def test_etag_gzip_suffix_stripped():
    client, _ = make_client(
        lambda r: httpx.Response(200, json={"id": "lead_1"}, headers={"etag": '"1-gzip"'})
    )
    _, etag = run(client.get_lead_with_etag("lead_1"))
    assert etag == '"1"'


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.create_activity("l", "call", "s", key="k"),
        lambda c: c.update_lead("l", {"deal_stage": "booked"}),
        lambda c: c.update_lead("l", {"deal_stage": "won"}),
        lambda c: c.create_quote("l", "t", key="k", quantity=11),
        lambda c: c.send_message("l", "sms", "hi", key="k"),
        lambda c: c.end_simulation("s", "done"),
        lambda c: c.dev_add_fault("bad.hook", "timeout"),
    ],
)
def test_local_validation_rejects_before_network(call):
    sent = []
    client, _ = make_client(lambda r: sent.append(r) or httpx.Response(200, json={}))
    with pytest.raises(ValueError):
        run(call(client))
    assert sent == []
