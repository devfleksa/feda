"""CodexClient tests with a fake `codex` binary (no network, no login)."""

import asyncio
import os
import stat
import sys
from types import SimpleNamespace

import pytest

from gc_agent.brain.codex import CodexClient, CodexUnavailable, to_strict_schema
from gc_agent.brain.llm import ChainLLM, FakeLLM, LLMError, OpenAIClient, make_llm

SCHEMA = {
    "type": "object",
    "properties": {
        "segment": {"type": "string", "enum": ["founder", "investor"]},
        "budget_usd": {"type": "number"},
        "tags": {
            "type": "array",
            "items": {"type": "object", "properties": {"t": {"type": "string"}}},
        },
    },
    "required": ["segment"],
}

# The fake reads FAKE_CODEX_MODE and behaves like `codex exec`: prompt on stdin,
# final message written to the file after -o, errors on stderr.
FAKE = r"""#!{py}
import json, os, sys
args = sys.argv[1:]
prompt = sys.stdin.read()
out = args[args.index("-o") + 1]
model = args[args.index("-m") + 1]
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
log = os.environ.get("FAKE_CODEX_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({{"model": model, "schema": "--output-schema" in args,
                            "prompt": prompt, "args": args}}) + "\n")
if mode == "bad_model" and model == "bad":
    sys.stderr.write('ERROR: {{"code":"model_not_found"}}\n'); sys.exit(1)
if mode == "reject_schema" and "--output-schema" in args:
    sys.stderr.write('ERROR: {{"code":"invalid_json_schema"}}\n'); sys.exit(1)
if mode == "hang":
    import time; time.sleep(30)
if mode == "garbage":
    open(out, "w").write("not json at all"); sys.exit(0)
if "--output-schema" in args or "JSON Schema" in prompt:
    open(out, "w").write(json.dumps({{"segment": "founder", "budget_usd": 300, "tags": []}}))
else:
    open(out, "w").write("pong")
"""


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    path = tmp_path / "codex"
    path.write_text(FAKE.format(py=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))

    def calls():
        import json

        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    return SimpleNamespace(binary=str(path), calls=calls)


def test_strict_schema_closes_objects_and_nullables_optional():
    s = to_strict_schema(SCHEMA)
    assert s["additionalProperties"] is False
    assert s["required"] == ["segment", "budget_usd", "tags"]
    assert s["properties"]["segment"]["type"] == "string"  # was required: unchanged
    assert s["properties"]["budget_usd"]["type"] == ["number", "null"]
    item = s["properties"]["tags"]["items"]
    assert item["additionalProperties"] is False and item["required"] == ["t"]
    assert SCHEMA.get("additionalProperties") is None  # input not mutated


def test_strict_schema_adds_none_to_optional_enum():
    s = to_strict_schema({"type": "object", "properties": {"x": {"type": "string", "enum": ["a"]}}})
    assert s["properties"]["x"]["enum"] == ["a", None]


def test_missing_binary_raises():
    with pytest.raises(CodexUnavailable):
        CodexClient(binary="definitely-not-a-codex-binary")


def test_plain_and_json(fake_codex):
    async def body():
        logged = []
        c = CodexClient(binary=fake_codex.binary, on_call=logged.append)
        assert await c.complete("Reply pong", "ping") == "pong"
        out = await c.complete_json("Extract", "I'm a founder", json_schema=SCHEMA)
        assert out["segment"] == "founder"
        calls = fake_codex.calls()
        assert calls[1]["schema"] is True
        assert (
            "SYSTEM:\nExtract" in calls[1]["prompt"]
            and "USER:\nI'm a founder" in calls[1]["prompt"]
        )
        args = calls[0]["args"]
        for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules"):
            assert flag in args
        assert args[args.index("-s") + 1] == "read-only"
        assert [x.ok for x in logged] == [True, True] and logged[0].model.startswith("codex:")

    asyncio.run(body())


def test_schema_rejected_falls_back_to_prompt_mode(fake_codex, monkeypatch):
    async def body():
        monkeypatch.setenv("FAKE_CODEX_MODE", "reject_schema")
        c = CodexClient(binary=fake_codex.binary)
        out = await c.complete_json("Extract", "hi", json_schema=SCHEMA)
        assert out["segment"] == "founder"
        assert [x["schema"] for x in fake_codex.calls()] == [True, False]
        await c.complete_json("Extract", "hi", json_schema=SCHEMA)  # mode remembered
        assert [x["schema"] for x in fake_codex.calls()] == [True, False, False]

    asyncio.run(body())


def test_rejected_model_falls_back_to_next(fake_codex, monkeypatch):
    async def body():
        monkeypatch.setenv("FAKE_CODEX_MODE", "bad_model")
        c = CodexClient(model="bad", fallback_models=["good"], binary=fake_codex.binary)
        assert await c.complete("s", "u") == "pong"
        assert [x["model"] for x in fake_codex.calls()] == ["bad", "good"]

    asyncio.run(body())


def test_timeout_kills_and_raises(fake_codex, monkeypatch):
    async def body():
        monkeypatch.setenv("FAKE_CODEX_MODE", "hang")
        c = CodexClient(binary=fake_codex.binary, timeout_s=0.5)
        with pytest.raises(LLMError, match="TimeoutError"):
            await c.complete("s", "u")

    asyncio.run(body())


def test_garbage_json_raises_llm_error(fake_codex, monkeypatch):
    async def body():
        monkeypatch.setenv("FAKE_CODEX_MODE", "garbage")
        c = CodexClient(binary=fake_codex.binary)
        with pytest.raises(LLMError, match="bad output"):
            await c.complete_json("s", "u", json_schema=SCHEMA)

    asyncio.run(body())


def test_chain_uses_next_provider_on_failure():
    async def body():
        class Broken:
            async def complete(self, *a, **k):
                raise LLMError("down")

            async def complete_json(self, *a, **k):
                raise LLMError("down")

        chain = ChainLLM([Broken(), FakeLLM(replies=["ok"])])
        assert await chain.complete("s", "u") == "ok"
        with pytest.raises(LLMError, match="all LLM providers failed"):
            await ChainLLM([Broken()]).complete("s", "u")

    asyncio.run(body())


def _settings(**kw):
    base = dict(
        llm_provider="codex",
        codex_model="gpt-5.6-luna",
        codex_fallback_models="",
        codex_reasoning_effort="low",
        codex_timeout_s=45.0,
        openai_api_key="",
        openai_model="",
        openai_base_url="",
        openai_fallback_models="",
        llm_timeout_s=25.0,
    )
    return SimpleNamespace(**{**base, **kw})


def test_make_llm_selects_provider(fake_codex, monkeypatch):
    monkeypatch.setenv("PATH", os.path.dirname(fake_codex.binary) + os.pathsep + os.environ["PATH"])
    assert isinstance(make_llm(_settings()), CodexClient)
    chain = make_llm(_settings(openai_api_key="k", openai_model="m"))
    assert isinstance(chain, ChainLLM)
    assert [type(c) for c in chain.clients] == [CodexClient, OpenAIClient]
    assert isinstance(
        make_llm(_settings(llm_provider="openai", openai_api_key="k", openai_model="m")),
        OpenAIClient,
    )
    with pytest.raises(ValueError):
        make_llm(_settings(llm_provider="nope"))
