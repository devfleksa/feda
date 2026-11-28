"""LLM client that runs the local ``codex`` CLI on a ChatGPT (Codex) subscription.

Use it when there is no API credit: ``LLM_PROVIDER=codex`` (see ``make_llm``). It needs
``codex login`` with a ChatGPT account on the machine that runs the agent, so it is a
development/test backend. Keep an OpenAI-compatible key as a fallback for long runs.

Each call is one ``codex exec`` subprocess, isolated from the developer's setup:
- ``--ignore-user-config`` / ``--ignore-rules``: no personal model, MCP servers, plugins;
- ``-s read-only`` + an empty temp working dir: the model cannot change files and does
  not pick up this repo's AGENTS.md;
- ``--ephemeral``: no session files;
- prompt on stdin, final answer via ``-o``; JSON via ``--output-schema`` (OpenAI strict
  mode, so the schema is converted with ``to_strict_schema``), falling back to a
  schema-in-prompt mode if the schema is rejected.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gc_agent.brain.llm import (
    BadOutput,
    CallHook,
    LLMCall,
    LLMError,
    _schema_instruction,
    check_required,
    parse_json_object,
)

log = logging.getLogger("gc_agent.llm.codex")

CODEX_MODES = ("schema", "prompt")

_DEV_INSTRUCTIONS = (
    "You are used as a plain text-completion backend inside another program. "
    "Never run shell commands, read files or use any tool. Answer only from the "
    "prompt, following the SYSTEM section exactly."
)


class CodexUnavailable(LLMError):
    """The codex binary is missing or not logged in."""


def to_strict_schema(schema: dict) -> dict:
    """Make a JSON Schema acceptable to OpenAI strict structured outputs.

    Every object gets ``additionalProperties: false`` and lists all its properties as
    required; properties that were optional become nullable instead.
    """
    s = copy.deepcopy(schema)

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for n in node:
                walk(n)
            return
        if not isinstance(node, dict):
            return
        props = node.get("properties")
        if isinstance(props, dict):
            required = set(node.get("required", []))
            for name, sub in props.items():
                if name not in required and isinstance(sub, dict):
                    _make_nullable(sub)
                walk(sub)
            node["required"] = list(props)
            node["additionalProperties"] = False
        for key in ("items", "anyOf", "oneOf", "allOf"):
            if key in node:
                walk(node[key])

    walk(s)
    return s


def _make_nullable(sub: dict) -> None:
    t = sub.get("type")
    if isinstance(t, str) and t != "null":
        sub["type"] = [t, "null"]
    elif isinstance(t, list) and "null" not in t:
        sub["type"] = [*t, "null"]
    if "enum" in sub and None not in sub["enum"]:
        sub["enum"] = [*sub["enum"], None]


def _schema_rejected(stderr: str) -> bool:
    s = stderr.lower()
    return "invalid_json_schema" in s or "invalid schema" in s


def _model_rejected(stderr: str) -> bool:
    s = stderr.lower()
    return "model_not_found" in s or "not supported when using codex" in s


def _last_error(stderr: str) -> str:
    lines = [ln for ln in stderr.splitlines() if "ERROR" in ln and "models_cache" not in ln]
    return (lines[-1] if lines else stderr.strip()[-300:])[:500]


@dataclass
class CodexClient:
    model: str = "gpt-5.6-luna"
    fallback_models: Sequence[str] = ()
    reasoning_effort: str = "low"
    timeout_s: float = 45.0
    max_concurrency: int = 3
    binary: str = "codex"
    on_call: CallHook | None = None
    _modes: dict[str, str] = field(default_factory=dict)  # model -> mode that works

    def __post_init__(self) -> None:
        path = shutil.which(self.binary)
        if path is None:
            raise CodexUnavailable(f"`{self.binary}` not found on PATH (npm i -g @openai/codex)")
        self._path = path
        self._sem = asyncio.Semaphore(self.max_concurrency)

    @classmethod
    def from_settings(cls, settings: Any = None, **kw: Any) -> CodexClient:
        if settings is None:
            from gc_agent.config import get_settings

            settings = get_settings()
        fallbacks = [m.strip() for m in settings.codex_fallback_models.split(",") if m.strip()]
        return cls(
            model=settings.codex_model,
            fallback_models=fallbacks,
            reasoning_effort=settings.codex_reasoning_effort,
            timeout_s=settings.codex_timeout_s,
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
                        check_required(parse_json_object(text), schema)
                        self._modes[model] = mode
                    return text
                except _SchemaRejected as exc:
                    errors.append(f"{model}/{mode}: {exc}")
                    continue  # try schema-in-prompt on the same model
                except (ValueError, json.JSONDecodeError) as exc:
                    errors.append(f"{model}/{mode}: bad output: {exc}")
                    continue
                except (TimeoutError, _CodexFailed) as exc:
                    errors.append(f"{model}/{mode}: {type(exc).__name__}: {exc}")
                    break  # next model
        raise LLMError("all codex models failed: " + " | ".join(errors))

    def _mode_ladder(self, model: str) -> list[str]:
        known = self._modes.get(model)
        return list(CODEX_MODES) if known is None else list(CODEX_MODES[CODEX_MODES.index(known) :])

    def _prompt(self, mode: str, system: str, user: str, schema: dict | None) -> str:
        sys_text = system
        if mode == "prompt" and schema is not None:
            sys_text = system + _schema_instruction(schema)
        return f"SYSTEM:\n{sys_text}\n\nUSER:\n{user}\n"

    async def _call(
        self, model: str, mode: str, system: str, user: str, schema: dict | None
    ) -> str:
        prompt = self._prompt(mode, system, user, schema)
        t0 = time.monotonic()
        output: str | None = None
        async with self._sem:
            with tempfile.TemporaryDirectory(prefix="gc-codex-") as tmp:
                out_file = Path(tmp) / "out.txt"
                args = [
                    self._path, "exec", "--ephemeral", "--skip-git-repo-check",
                    "--ignore-user-config", "--ignore-rules", "-s", "read-only",
                    "-C", tmp, "-m", model,
                    "-c", f"model_reasoning_effort={json.dumps(self.reasoning_effort)}",
                    "-c", f"developer_instructions={json.dumps(_DEV_INSTRUCTIONS)}",
                    "-o", str(out_file),
                ]  # fmt: skip
                if mode == "schema" and schema is not None:
                    schema_file = Path(tmp) / "schema.json"
                    schema_file.write_text(json.dumps(to_strict_schema(schema)))
                    args += ["--output-schema", str(schema_file)]
                args.append("-")  # prompt from stdin
                try:
                    stderr = await self._exec(args, prompt)
                    output = out_file.read_text().strip() if out_file.exists() else ""
                    if not output:
                        err = _last_error(stderr)
                        if _schema_rejected(stderr):
                            raise _SchemaRejected(err)
                        if _model_rejected(stderr) or "ERROR" in stderr:
                            raise _CodexFailed(err)
                        raise BadOutput("empty completion")
                    await self._log(model, mode, prompt, output, t0, None)
                    return output
                except Exception as exc:
                    await self._log(model, mode, prompt, output, t0, exc)
                    raise

    async def _exec(self, args: list[str], prompt: str) -> str:
        env = {**os.environ, "NO_COLOR": "1"}
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(prompt.encode()), self.timeout_s)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        return err.decode(errors="replace")

    async def _log(self, model, mode, prompt, output, t0, exc) -> None:
        call = LLMCall(
            model=f"codex:{model}",
            mode=mode,
            system="",
            user=prompt,
            output=output,
            latency_s=time.monotonic() - t0,
            ok=exc is None,
            error=None if exc is None else f"{type(exc).__name__}: {exc}"[:500],
        )
        log.debug("llm codex:%s/%s %.2fs ok=%s", model, mode, call.latency_s, call.ok)
        if self.on_call is None:
            return
        try:
            r = self.on_call(call)
            if asyncio.iscoroutine(r):
                await r
        except Exception:
            log.exception("on_call hook failed")


class _SchemaRejected(Exception):
    pass


class _CodexFailed(Exception):
    pass
