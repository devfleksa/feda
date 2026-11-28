"""Provider-agnostic LLM interface (ADR-0002).

All LLM calls go through an ``LLMClient`` so they can be logged (llm_calls table),
mocked in tests and swapped between providers. Default implementation:
``OpenAIClient``, which talks to any OpenAI-compatible endpoint (OpenAI, OpenRouter).

Built for free/cheap OpenRouter models, which are often slow, rate-limited or lack
structured-output support:
- a hard per-call timeout (voice turns must answer in well under 60 s);
- a list of fallback models tried in order on rate limits, timeouts and 5xx;
- JSON output via a ladder: ``json_schema`` → ``json_object`` → plain prompt +
  tolerant parsing. The mode that works is remembered per model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import openai

log = logging.getLogger("gc_agent.llm")

JSON_MODES = ("json_schema", "json_object", "prompt")


class LLMError(Exception):
    """Every model we tried failed (or returned nothing usable)."""


class BadOutput(ValueError):
    """The model answered, but unusably (empty, not JSON, missing required fields).
    Try the next JSON mode on the same model, then the next model."""


def check_required(obj: dict, schema: dict) -> None:
    missing = [k for k in schema.get("required", []) if k not in obj]
    if missing:
        raise BadOutput(f"missing required fields {missing}")


class LLMClient(Protocol):
    async def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        """Return the model's text (or a JSON string when ``json_schema`` is given)."""
        ...

    async def complete_json(self, system: str, user: str, *, json_schema: dict) -> dict:
        """Return the model's answer parsed as a JSON object."""
        ...


@dataclass
class LLMCall:
    """One attempt, for the llm_calls log."""

    model: str
    mode: str
    system: str
    user: str
    output: str | None
    latency_s: float
    ok: bool
    error: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


CallHook = Callable[[LLMCall], Awaitable[None] | None]


def parse_json_object(text: str) -> dict:
    """Parse a JSON object from model output, tolerating ```json fences and chatter."""
    s = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if fence:
        s = fence.group(1).strip()
    try:
        out = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start == -1 or end <= start:
            raise
        out = json.loads(s[start : end + 1])
    if not isinstance(out, dict):
        raise ValueError(f"expected a JSON object, got {type(out).__name__}")
    return out


def _schema_instruction(schema: dict) -> str:
    return (
        "\n\nRespond with ONLY a single JSON object (no prose, no code fences) that "
        "matches this JSON Schema:\n" + json.dumps(schema, ensure_ascii=False)
    )


def _is_format_unsupported(exc: openai.BadRequestError) -> bool:
    msg = str(exc).lower()
    return any(w in msg for w in ("response_format", "json_schema", "json mode", "structured"))


@dataclass
class OpenAIClient:
    model: str
    api_key: str
    base_url: str | None = None
    fallback_models: Sequence[str] = ()
    timeout_s: float = 25.0
    temperature: float = 0.3
    max_tokens: int = 800
    on_call: CallHook | None = None
    http_client: Any = None  # tests inject an httpx.AsyncClient with a mock transport
    _modes: dict[str, str] = field(default_factory=dict)  # model -> json mode that works

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is empty")
        if not self.model:
            raise ValueError("OPENAI_MODEL is empty")
        self._client = openai.AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url or None,
            timeout=self.timeout_s,
            max_retries=0,  # we handle retries via fallback models
            http_client=self.http_client,
        )

    @classmethod
    def from_settings(cls, settings: Any = None, **kw: Any) -> OpenAIClient:
        if settings is None:
            from gc_agent.config import get_settings

            settings = get_settings()
        fallbacks = [m.strip() for m in settings.openai_fallback_models.split(",") if m.strip()]
        return cls(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url or None,
            fallback_models=fallbacks,
            timeout_s=settings.llm_timeout_s,
            **kw,
        )

    @property
    def models(self) -> list[str]:
        return [self.model, *[m for m in self.fallback_models if m != self.model]]

    async def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        if json_schema is not None:
            return json.dumps(await self.complete_json(system, user, json_schema=json_schema))
        return await self._run(system, user, schema=None)

    async def complete_json(self, system: str, user: str, *, json_schema: dict) -> dict:
        return parse_json_object(await self._run(system, user, schema=json_schema))

    async def _run(self, system: str, user: str, *, schema: dict | None) -> str:
        errors: list[str] = []
        for model in self.models:
            modes = ["text"] if schema is None else self._mode_ladder(model)
            for mode in modes:
                try:
                    text = await self._call(model, mode, system, user, schema)
                    if schema is not None:
                        check_required(parse_json_object(text), schema)  # else next mode
                        self._modes[model] = mode
                    return text
                except openai.BadRequestError as exc:
                    if schema is not None and _is_format_unsupported(exc) and mode != "prompt":
                        continue  # try the next, simpler JSON mode on the same model
                    errors.append(f"{model}/{mode}: {exc}")
                    break
                except (ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"{model}/{mode}: bad output: {exc}")
                    continue  # next JSON mode; after the last one, next model
                except (
                    TimeoutError,
                    openai.RateLimitError,
                    openai.APITimeoutError,
                    openai.APIConnectionError,
                    openai.InternalServerError,
                    openai.NotFoundError,
                    openai.PermissionDeniedError,
                ) as exc:
                    errors.append(f"{model}/{mode}: {type(exc).__name__}: {exc}")
                    break  # next model
        raise LLMError("all models failed: " + " | ".join(errors))

    def _mode_ladder(self, model: str) -> list[str]:
        known = self._modes.get(model)
        return list(JSON_MODES) if known is None else list(JSON_MODES[JSON_MODES.index(known) :])

    async def _call(
        self, model: str, mode: str, system: str, user: str, schema: dict | None
    ) -> str:
        kwargs: dict[str, Any] = {}
        sys_text = system
        if mode == "json_schema":
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": schema, "strict": False},
            }
        elif mode == "json_object":
            kwargs["response_format"] = {"type": "json_object"}
            sys_text = system + _schema_instruction(schema or {})
        elif mode == "prompt":
            sys_text = system + _schema_instruction(schema or {})

        t0 = time.monotonic()
        output: str | None = None
        usage = None
        try:
            resp = await asyncio.wait_for(
                self._client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": sys_text},
                        {"role": "user", "content": user},
                    ],
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    **kwargs,
                ),
                timeout=self.timeout_s + 2,
            )
            usage = resp.usage
            output = (resp.choices[0].message.content or "").strip() if resp.choices else ""
            if not output:
                raise BadOutput("empty completion")
            await self._log(model, mode, sys_text, user, output, t0, usage, None)
            return output
        except Exception as exc:
            await self._log(model, mode, sys_text, user, output, t0, usage, exc)
            raise

    async def _log(self, model, mode, system, user, output, t0, usage, exc) -> None:
        call = LLMCall(
            model=model,
            mode=mode,
            system=system,
            user=user,
            output=output,
            latency_s=time.monotonic() - t0,
            ok=exc is None,
            error=None if exc is None else f"{type(exc).__name__}: {exc}"[:500],
            prompt_tokens=getattr(usage, "prompt_tokens", None),
            completion_tokens=getattr(usage, "completion_tokens", None),
        )
        log.debug("llm %s/%s %.2fs ok=%s", model, mode, call.latency_s, call.ok)
        if self.on_call is None:
            return
        try:
            r = self.on_call(call)
            if asyncio.iscoroutine(r):
                await r
        except Exception:
            log.exception("on_call hook failed")


@dataclass
class FakeLLM:
    """Scripted LLM for tests: returns queued replies in order and records prompts."""

    replies: list[str] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)

    async def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        self.calls.append((system, user))
        if not self.replies:
            raise LLMError("FakeLLM has no replies left")
        return self.replies.pop(0)

    async def complete_json(self, system: str, user: str, *, json_schema: dict) -> dict:
        return parse_json_object(await self.complete(system, user, json_schema=json_schema))


@dataclass
class ChainLLM:
    """Try several LLM clients in order (e.g. Codex subscription, then an API key)."""

    clients: Sequence[LLMClient]

    async def complete(self, system: str, user: str, *, json_schema: dict | None = None) -> str:
        return await self._first("complete", system, user, json_schema=json_schema)

    async def complete_json(self, system: str, user: str, *, json_schema: dict) -> dict:
        return await self._first("complete_json", system, user, json_schema=json_schema)

    async def _first(self, method: str, *args: Any, **kw: Any) -> Any:
        errors: list[str] = []
        for c in self.clients:
            try:
                return await getattr(c, method)(*args, **kw)
            except LLMError as exc:
                errors.append(f"{type(c).__name__}: {exc}")
        raise LLMError("all LLM providers failed: " + " | ".join(errors))


def make_llm(settings: Any = None, *, on_call: CallHook | None = None) -> LLMClient:
    """Build the LLM client chosen by ``LLM_PROVIDER``.

    - ``openai``: OpenAI-compatible API key (OpenRouter, OpenAI). The default.
    - ``codex``: the local ``codex`` CLI on a ChatGPT subscription; if an
      ``OPENAI_API_KEY`` and ``OPENAI_MODEL`` are also set, they are the fallback.
    """
    if settings is None:
        from gc_agent.config import get_settings

        settings = get_settings()
    provider = settings.llm_provider.strip().lower()
    if provider == "openai":
        return OpenAIClient.from_settings(settings, on_call=on_call)
    if provider == "codex":
        from gc_agent.brain.codex import CodexClient

        codex = CodexClient.from_settings(settings, on_call=on_call)
        if settings.openai_api_key and settings.openai_model:
            return ChainLLM([codex, OpenAIClient.from_settings(settings, on_call=on_call)])
        return codex
    raise ValueError(f"unknown LLM_PROVIDER {settings.llm_provider!r} (use openai or codex)")
