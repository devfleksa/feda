"""OpenAIClient tests against a fake OpenAI-compatible server (no network, no key)."""

import asyncio
import json

import httpx
import pytest

from gc_agent.brain.llm import FakeLLM, LLMError, OpenAIClient, parse_json_object

SCHEMA = {"type": "object", "properties": {"budget_usd": {"type": "number"}}}


def run(coro):
    return asyncio.run(coro)


def completion(content):
    return httpx.Response(
        200,
        json={
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
    )


def oai_error(status, msg):
    return httpx.Response(status, json={"error": {"message": msg, "type": "x", "code": status}})


def make(handler, **kw):
    calls = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c = OpenAIClient(
        model="main:free",
        api_key="sk-test",
        base_url="https://llm.test/v1",
        http_client=http,
        on_call=calls.append,
        **kw,
    )
    return c, calls


def body(req):
    return json.loads(req.content)


def test_plain_completion_and_log():
    c, calls = make(lambda r: completion("Merhaba!"))
    assert run(c.complete("sys", "hi")) == "Merhaba!"
    assert calls[0].ok and calls[0].model == "main:free" and calls[0].prompt_tokens == 10


def test_json_schema_mode_first():
    seen = []

    def h(req):
        seen.append(body(req).get("response_format", {}).get("type"))
        return completion('{"budget_usd": 300}')

    c, _ = make(h)
    assert run(c.complete_json("sys", "my budget is $300", json_schema=SCHEMA)) == {
        "budget_usd": 300
    }
    assert seen == ["json_schema"]


def test_falls_down_json_ladder_and_remembers():
    seen = []

    def h(req):
        rf = body(req).get("response_format", {}).get("type")
        seen.append(rf)
        if rf is not None:
            return oai_error(400, "response_format is not supported for this model")
        return completion('Sure! ```json\n{"budget_usd": 250}\n```')

    c, _ = make(h)
    assert run(c.complete_json("s", "u", json_schema=SCHEMA)) == {"budget_usd": 250}
    assert seen == ["json_schema", "json_object", None]
    seen.clear()
    run(c.complete_json("s", "u", json_schema=SCHEMA))
    assert seen == [None]  # remembered: goes straight to prompt mode


def test_fallback_model_on_rate_limit():
    models = []

    def h(req):
        m = body(req)["model"]
        models.append(m)
        return oai_error(429, "rate limited") if m == "main:free" else completion("ok")

    c, calls = make(h, fallback_models=["backup:free"])
    assert run(c.complete("s", "u")) == "ok"
    assert models == ["main:free", "backup:free"]
    assert [x.ok for x in calls] == [False, True]


def test_empty_completion_moves_to_next_model():
    def h(req):
        return completion("") if body(req)["model"] == "main:free" else completion("ok")

    c, _ = make(h, fallback_models=["backup:free"])
    assert run(c.complete("s", "u")) == "ok"


def test_all_fail_raises_llm_error():
    c, _ = make(lambda r: oai_error(503, "down"), fallback_models=["b"])
    with pytest.raises(LLMError):
        run(c.complete("s", "u"))


def test_parse_json_object_tolerant():
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object('Here you go: {"a": {"b": 2}} thanks') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        parse_json_object("[1, 2]")


def test_fake_llm():
    f = FakeLLM(replies=['{"x": 1}'])
    assert run(f.complete_json("s", "u", json_schema={})) == {"x": 1}
    assert f.calls == [("s", "u")]


REQ_SCHEMA = {"type": "object", "properties": {"a": {}}, "required": ["a"]}


def test_empty_json_answer_steps_down_ladder_same_model():
    seen = []

    def h(req):
        b = body(req)
        seen.append((b["model"], b.get("response_format", {}).get("type")))
        return completion("") if "response_format" in b else completion('{"a": 1}')

    c, _ = make(h, fallback_models=["backup:free"])
    assert run(c.complete_json("s", "u", json_schema=REQ_SCHEMA)) == {"a": 1}
    assert seen == [("main:free", "json_schema"), ("main:free", "json_object"), ("main:free", None)]


def test_missing_required_fields_rejected():
    def h(req):
        if body(req)["model"] == "main:free":
            return completion('{"something_else": 1}')
        return completion('{"a": 2}')

    c, _ = make(h, fallback_models=["backup:free"])
    assert run(c.complete_json("s", "u", json_schema=REQ_SCHEMA)) == {"a": 2}
