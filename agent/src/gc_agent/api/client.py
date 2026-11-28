"""Typed client for the sandbox REST API.

Owns: Bearer auth, base URL, retries on retryable errors honouring Retry-After
(429 RATE_LIMITED / TEAM_BUSY, 503), a concurrency cap, deterministic
Idempotency-Key generation, and logging of X-Request-Id / X-RateLimit-* headers.
Does NOT make business decisions.

Retry rules (see docs/challenge/api-notes.md):
- 429 / 503 / 409 IDEMPOTENCY_IN_PROGRESS / any error with ``retryable: true`` are
  retried, waiting ``Retry-After`` when the server sends it.
- Network errors and timeouts are retried only when the call is safe to repeat:
  a GET/DELETE, or a write that carries an Idempotency-Key (the server replays the
  stored response). A keyless POST is never retried after a network error.
- Every retry reuses the same Idempotency-Key.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

log = logging.getLogger("gc_agent.api")

Channel = Literal["whatsapp", "email"]
Disposition = Literal["follow_up_requested", "completed", "not_interested", "callback_requested"]
ActivityType = Literal["call_summary", "follow_up_task", "touchpoint"]
DealStage = Literal[
    "new", "contacted", "interested", "qualified", "proposal_sent", "not_interested", "booked"
]
FaultHook = Literal[
    "orders.confirm.response",
    "holds.create",
    "message.delivery",
    "event.delivery",
    "webhook.delivery",
    "persona.reply",
]
# Enum values from openapi.json; checked locally so a typo fails fast instead of a 400.
_ENUMS: dict[str, tuple[str, ...]] = {
    "channel": ("whatsapp", "email"),
    "disposition": Disposition.__args__,
    "activity_type": ActivityType.__args__,
    "deal_stage": DealStage.__args__,
    "fault_hook": FaultHook.__args__,
}


def _check_enum(kind: str, value: str | None) -> None:
    if value is not None and value not in _ENUMS[kind]:
        raise ValueError(f"{kind}={value!r} not one of {_ENUMS[kind]}")


def _check_len(name: str, value: str | None, limit: int) -> None:
    if value is not None and len(value) > limit:
        raise ValueError(f"{name} exceeds {limit} chars")


RETRYABLE_STATUS = {429, 502, 503, 504}
RETRYABLE_CODES = {"RATE_LIMITED", "TEAM_BUSY", "TEMPORARILY_OVERLOADED", "IDEMPOTENCY_IN_PROGRESS"}


def idem_key(*parts: object) -> str:
    """Deterministic Idempotency-Key from the parts that identify one business action.

    Same parts → same key, so a retry (even after a crash/restart) can never create
    a second quote/hold/order/message. Example: ``idem_key("confirm", lead_id, quote_id)``.
    Output: ``gc-<action>-<sha256 prefix>`` (printable ASCII, no spaces, ≤ 255 chars).
    """
    if not parts:
        raise ValueError("idem_key needs at least one part")
    raw = "\x1f".join(str(p) for p in parts)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]
    action = "".join(c for c in str(parts[0]) if c.isalnum() or c in "-_")[:40] or "x"
    return f"gc-{action}-{digest}"


@dataclass
class ApiResponse:
    status: int
    data: Any
    headers: httpx.Headers
    request_id: str | None
    replayed: bool = False

    @property
    def etag(self) -> str | None:
        """ETag for If-Match. A proxy appends ``-gzip`` to compressed responses
        (seen 2026-11-28: ``"1-gzip"`` vs ``"1"`` uncompressed); strip it so If-Match
        carries the server's real version."""
        tag = self.headers.get("etag")
        if tag and tag.endswith('-gzip"'):
            tag = tag[: -len('-gzip"')] + '"'
        return tag


@dataclass
class ApiError(Exception):
    status: int
    code: str
    message: str
    request_id: str | None = None
    retryable: bool = False
    details: Any = None
    retry_after: float | None = None
    method: str = ""
    path: str = ""
    attempts: int = 1
    extra: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return (
            f"{self.method} {self.path} -> {self.status} {self.code}: {self.message} "
            f"(request_id={self.request_id}, attempts={self.attempts})"
        )


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form: fall back to our own backoff


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    """Drop None values so optional params/body fields are simply not sent."""
    return {k: v for k, v in d.items() if v is not None}


ResponseHook = Callable[[str, str, ApiResponse | ApiError, float], Awaitable[None] | None]


class SandboxClient:
    """Async client for ``https://hackathon.girisimciler.co/api/v1``.

    Use as ``async with SandboxClient(key) as api: await api.me()``.
    Endpoint methods return the parsed JSON body; use :meth:`request` when you also
    need headers (ETag, Idempotent-Replayed, rate limits).
    """

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://hackathon.girisimciler.co/api/v1",
        *,
        timeout: float = 20.0,
        max_attempts: int = 5,
        max_concurrency: int = 4,
        backoff_base: float = 0.5,
        backoff_cap: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_response: ResponseHook | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("SANDBOX_API_KEY is empty")
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )
        self._sem = asyncio.Semaphore(max_concurrency)
        self.max_attempts = max_attempts
        self.backoff_base = backoff_base
        self.backoff_cap = backoff_cap
        self._sleep = sleep
        self._on_response = on_response
        self.last_rate_limit: dict[str, str] = {}
        self.last_business_version: str | None = None

    @classmethod
    def from_settings(cls, settings: Any = None, **kw: Any) -> SandboxClient:
        if settings is None:
            from gc_agent.config import get_settings

            settings = get_settings()
        return cls(settings.sandbox_api_key, settings.sandbox_api_base_url, **kw)

    async def __aenter__(self) -> SandboxClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ core

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        idempotency_key: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> ApiResponse:
        method = method.upper()
        hdrs = dict(headers or {})
        if idempotency_key is not None:
            if not (1 <= len(idempotency_key) <= 255) or not all(
                33 <= ord(c) <= 126 for c in idempotency_key
            ):
                raise ValueError(f"invalid Idempotency-Key: {idempotency_key!r}")
            hdrs["Idempotency-Key"] = idempotency_key
        safe_to_repeat = method in ("GET", "DELETE", "HEAD") or idempotency_key is not None
        params = _clean(params) if params else None

        attempt = 0
        while True:
            attempt += 1
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            try:
                async with self._sem:
                    resp = await self._http.request(
                        method, path, params=params, json=json, headers=hdrs
                    )
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                if safe_to_repeat and attempt < self.max_attempts:
                    wait = self._backoff(attempt)
                    log.warning(
                        "%s %s network error %r; retry %d in %.1fs",
                        method,
                        path,
                        exc,
                        attempt,
                        wait,
                    )
                    await self._sleep(wait)
                    continue
                err = ApiError(
                    status=0,
                    code="NETWORK_ERROR",
                    message=repr(exc),
                    retryable=safe_to_repeat,
                    method=method,
                    path=path,
                    attempts=attempt,
                )
                await self._notify(method, path, err, loop.time() - t0)
                raise err from exc

            elapsed = loop.time() - t0
            self._record_headers(resp)
            request_id = resp.headers.get("x-request-id")

            if resp.status_code < 400:
                data = self._json(resp)
                out = ApiResponse(
                    status=resp.status_code,
                    data=data,
                    headers=resp.headers,
                    request_id=request_id,
                    replayed=resp.headers.get("idempotent-replayed", "").lower() == "true",
                )
                log.debug(
                    "%s %s -> %d (%.0f ms, rid=%s%s)",
                    method,
                    path,
                    resp.status_code,
                    elapsed * 1000,
                    request_id,
                    ", replayed" if out.replayed else "",
                )
                await self._notify(method, path, out, elapsed)
                return out

            err = self._error(resp, method, path, attempt)
            should_retry = (
                err.status in RETRYABLE_STATUS or err.code in RETRYABLE_CODES or err.retryable
            )
            if (
                should_retry
                and attempt < self.max_attempts
                and (
                    safe_to_repeat or err.status in (429, 503)  # rejected before processing
                )
            ):
                wait = err.retry_after if err.retry_after is not None else self._backoff(attempt)
                wait = min(wait, self.backoff_cap * 4)
                log.warning(
                    "%s %s -> %d %s (rid=%s); retry %d in %.1fs",
                    method,
                    path,
                    err.status,
                    err.code,
                    request_id,
                    attempt,
                    wait,
                )
                await self._sleep(wait)
                continue

            log.info(
                "%s %s -> %d %s: %s (rid=%s)",
                method,
                path,
                err.status,
                err.code,
                err.message,
                request_id,
            )
            await self._notify(method, path, err, elapsed)
            raise err

    def _backoff(self, attempt: int) -> float:
        base = min(self.backoff_cap, self.backoff_base * 2 ** (attempt - 1))
        return base * (0.5 + random.random() / 2)

    def _record_headers(self, resp: httpx.Response) -> None:
        rl = {k: v for k, v in resp.headers.items() if k.lower().startswith("x-ratelimit")}
        if rl:
            self.last_rate_limit = rl
        bv = resp.headers.get("x-business-version")
        if bv:
            self.last_business_version = bv

    @staticmethod
    def _json(resp: httpx.Response) -> Any:
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def _error(self, resp: httpx.Response, method: str, path: str, attempt: int) -> ApiError:
        body = self._json(resp)
        e = body.get("error", {}) if isinstance(body, dict) else {}
        if not isinstance(e, dict):
            e = {}
        return ApiError(
            status=resp.status_code,
            code=str(e.get("code") or f"HTTP_{resp.status_code}"),
            message=str(e.get("message") or (body if isinstance(body, str) else ""))[:500],
            request_id=e.get("request_id") or resp.headers.get("x-request-id"),
            retryable=bool(e.get("retryable", False)),
            details=e.get("details"),
            retry_after=_parse_retry_after(resp.headers.get("retry-after")),
            method=method,
            path=path,
            attempts=attempt,
        )

    async def _notify(
        self, method: str, path: str, result: ApiResponse | ApiError, elapsed: float
    ) -> None:
        if self._on_response is None:
            return
        try:
            r = self._on_response(method, path, result, elapsed)
            if asyncio.iscoroutine(r):
                await r
        except Exception:  # a logging hook must never break an API call
            log.exception("on_response hook failed")

    async def _get(self, path: str, **params: Any) -> Any:
        return (await self.request("GET", path, params=params)).data

    async def _post(self, path: str, body: dict[str, Any] | None, key: str | None) -> Any:
        return (
            await self.request(
                "POST", path, json=_clean(body) if body is not None else None, idempotency_key=key
            )
        ).data

    async def paginate(
        self, path: str, *, limit: int = 200, **params: Any
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield every item across cursor pages (``{data, next_cursor, has_more}``)."""
        cursor: str | None = None
        while True:
            page = await self._get(path, limit=limit, cursor=cursor, **params)
            for item in page.get("data", []):
                yield item
            cursor = page.get("next_cursor")
            if not page.get("has_more") or not cursor:
                return

    # ------------------------------------------------------------ identity / run

    async def me(self) -> dict:
        return await self._get("/me")

    async def current_run(self) -> dict:
        return await self._get("/runs/current")

    async def list_runs(self) -> dict:
        return await self._get("/runs")

    async def create_run(self, key: str | None = None) -> dict:
        return await self._post("/runs", None, key)

    async def reset_run(self, run_id: str) -> dict:
        return await self._post(f"/runs/{run_id}/reset", None, None)

    async def run_state(self, run_id: str) -> dict:
        return await self._get(f"/runs/{run_id}/state")

    async def run_audit(self, run_id: str, *, limit: int = 200, cursor: str | None = None) -> dict:
        return await self._get(f"/runs/{run_id}/audit", limit=limit, cursor=cursor)

    # --------------------------------------------------------------- knowledge

    async def event_info(self) -> dict:
        return await self._get("/event")

    async def tickets(self) -> Any:
        return await self._get("/tickets")

    async def ticket(self, tier_id: str) -> dict:
        return await self._get(f"/tickets/{tier_id}")

    async def campaigns(self, at: str | None = None) -> Any:
        return await self._get("/campaigns", at=at)

    async def agenda(self) -> Any:
        return await self._get("/agenda")

    async def meeting_slots(self) -> Any:
        return await self._get("/meeting-slots")

    async def faq(self, category: str | None = None) -> Any:
        return await self._get("/faq", category=category)

    async def policies(self) -> Any:
        return await self._get("/policies")

    # --------------------------------------------------------------------- CRM

    async def list_leads(
        self,
        *,
        market: str | None = None,
        segment: str | None = None,
        deal_stage: str | None = None,
        q: str | None = None,
    ) -> list[dict]:
        return [
            x
            async for x in self.paginate(
                "/leads", market=market, segment=segment, deal_stage=deal_stage, q=q
            )
        ]

    async def get_lead(self, lead_id: str) -> dict:
        return await self._get(f"/leads/{lead_id}")

    async def get_lead_with_etag(self, lead_id: str) -> tuple[dict, str | None]:
        r = await self.request("GET", f"/leads/{lead_id}")
        return r.data, r.etag

    async def update_lead(
        self,
        lead_id: str,
        fields: dict[str, Any],
        *,
        if_match: str | None = None,
        key: str | None = None,
    ) -> dict:
        """PATCH allow-listed fields. Stale ``if_match`` → ApiError(412): refetch, retry."""
        _check_enum("deal_stage", fields.get("deal_stage"))
        if fields.get("deal_stage") == "booked":
            raise ValueError("deal_stage 'booked' is set by the server only")
        headers = {"If-Match": if_match} if if_match else None
        return (
            await self.request(
                "PATCH",
                f"/leads/{lead_id}",
                json=_clean(fields),
                idempotency_key=key,
                headers=headers,
            )
        ).data

    async def lead_timeline(self, lead_id: str, *, order: str | None = None) -> list[dict]:
        return [x async for x in self.paginate(f"/leads/{lead_id}/timeline", order=order)]

    async def create_activity(
        self,
        lead_id: str,
        type: ActivityType,
        summary: str,
        *,
        key: str,
        due_at: str | None = None,
    ) -> dict:
        _check_enum("activity_type", type)
        _check_len("summary", summary, 4000)
        body = {"lead_id": lead_id, "type": type, "summary": summary, "due_at": due_at}
        return await self._post("/activities", body, key)

    # ---------------------------------------------------------------- commerce

    async def create_quote(
        self,
        lead_id: str,
        tier_id: str,
        *,
        key: str,
        quantity: int | None = None,
        campaign_code: str | Sequence[str] | None = None,
    ) -> dict:
        if quantity is not None and not 1 <= quantity <= 10:
            raise ValueError("quantity must be 1-10")
        if isinstance(campaign_code, (list, tuple)):
            campaign_code = list(campaign_code)
        body = {
            "lead_id": lead_id,
            "tier_id": tier_id,
            "quantity": quantity,
            "campaign_code": campaign_code,
        }
        return await self._post("/quotes", body, key)

    async def get_quote(self, quote_id: str) -> dict:
        return await self._get(f"/quotes/{quote_id}")

    async def create_hold(self, quote_id: str, *, key: str) -> dict:
        return await self._post("/ticket-holds", {"quote_id": quote_id}, key)

    async def get_hold(self, hold_id: str) -> dict:
        return await self._get(f"/ticket-holds/{hold_id}")

    async def release_hold(self, hold_id: str, *, key: str | None = None) -> Any:
        return (await self.request("DELETE", f"/ticket-holds/{hold_id}", idempotency_key=key)).data

    async def confirm_order(
        self, quote_id: str, hold_id: str, *, key: str, approval_id: str | None = None
    ) -> dict:
        body = {"quote_id": quote_id, "hold_id": hold_id, "approval_id": approval_id}
        return await self._post("/orders/confirm", body, key)

    async def list_orders(self, lead_id: str | None = None) -> list[dict]:
        return [x async for x in self.paginate("/orders", lead_id=lead_id)]

    async def get_order(self, order_id: str) -> dict:
        return await self._get(f"/orders/{order_id}")

    async def cancel_order(self, order_id: str, *, key: str) -> dict:
        return await self._post(f"/orders/{order_id}/cancel", None, key)

    async def create_eligibility_request(
        self, lead_id: str, tier_id: str, *, key: str, note: str | None = None
    ) -> dict:
        body = {"lead_id": lead_id, "tier_id": tier_id, "note": note}
        return await self._post("/eligibility-requests", body, key)

    async def list_eligibility_requests(
        self, lead_id: str | None = None, state: str | None = None
    ) -> Any:
        return await self._get("/eligibility-requests", lead_id=lead_id, state=state)

    async def create_matchmaking_request(
        self, lead_id: str, slot_id: str, *, key: str, note: str | None = None
    ) -> dict:
        """A *request* only: never tell the customer a meeting is arranged."""
        body = {"lead_id": lead_id, "slot_id": slot_id, "note": note}
        return await self._post("/matchmaking-requests", body, key)

    async def list_matchmaking_requests(
        self, lead_id: str | None = None, state: str | None = None
    ) -> Any:
        return await self._get("/matchmaking-requests", lead_id=lead_id, state=state)

    # -------------------------------------------------------- WhatsApp / e-mail

    async def send_message(
        self,
        lead_id: str,
        channel: Channel,
        text: str,
        *,
        key: str,
        subject: str | None = None,
        thread_id: str | None = None,
        in_reply_to: str | None = None,
    ) -> dict:
        """202 queued. Consent MUST be checked by the policy guard before calling this:
        even a blocked attempt is audited and counts against ``no_contact``."""
        _check_enum("channel", channel)
        _check_len("text", text, 4000)
        _check_len("subject", subject, 200)
        body = {
            "lead_id": lead_id,
            "channel": channel,
            "text": text,
            "subject": subject,
            "thread_id": thread_id,
            "in_reply_to": in_reply_to,
        }
        return await self._post("/messages", body, key)

    async def list_messages(
        self,
        *,
        lead_id: str | None = None,
        channel: Channel | None = None,
        thread_id: str | None = None,
    ) -> list[dict]:
        return [
            x
            async for x in self.paginate(
                "/messages", lead_id=lead_id, channel=channel, thread_id=thread_id
            )
        ]

    async def get_message(self, message_id: str) -> dict:
        return await self._get(f"/messages/{message_id}")

    # ------------------------------------------------------------------- voice

    async def start_simulation(
        self,
        lead_id: str,
        *,
        key: str,
        persona_id: str | None = None,
        scenario_id: str | None = None,
        mode: str | None = "ai_to_ai_voice",
    ) -> dict:
        """202 with the customer's first turn in ``next``. Consent-check first (voice)."""
        body = {
            "lead_id": lead_id,
            "persona_id": persona_id,
            "scenario_id": scenario_id,
            "mode": mode,
        }
        return await self._post("/simulations/start", body, key)

    async def simulation_turn(
        self, simulation_id: str, text: str, *, key: str | None = None
    ) -> dict:
        """Returns the customer's next turn. Pass ``key`` (e.g. idem_key("turn", sim, n))
        so a timed-out turn can be retried without posting twice. 60 s silence = timeout."""
        _check_len("text", text, 4000)
        return await self._post(f"/simulations/{simulation_id}/turns", {"text": text}, key)

    async def end_simulation(
        self, simulation_id: str, disposition: Disposition, *, key: str | None = None
    ) -> dict:
        _check_enum("disposition", disposition)
        return await self._post(
            f"/simulations/{simulation_id}/end", {"disposition": disposition}, key
        )

    async def get_simulation(self, simulation_id: str) -> dict:
        return await self._get(f"/simulations/{simulation_id}")

    async def list_simulations(self, lead_id: str | None = None) -> list[dict]:
        return [x async for x in self.paginate("/simulations", lead_id=lead_id)]

    # ------------------------------------------------------------------ events

    async def events(
        self, after: str | None = None, *, limit: int = 200, types: Sequence[str] | None = None
    ) -> dict:
        """One page: ``{data, next_cursor, has_more, poll_after_ms}``. At-least-once:
        the orchestrator dedupes by ``event_id``."""
        return await self._get(
            "/events", after=after, limit=limit, types=",".join(types) if types else None
        )

    # ----------------------------------------------------------------- dev lab

    async def dev_customer_approval(
        self, lead_id: str, quote_id: str, *, key: str | None = None
    ) -> dict:
        """Dev runs only: simulate the customer's recorded "yes" to a quote."""
        return await self._post(
            "/dev/customer-approval", {"lead_id": lead_id, "quote_id": quote_id}, key
        )

    async def dev_evaluate(
        self,
        scenario_id: str | None = None,
        agent_version: str | None = None,
        *,
        key: str | None = None,
    ) -> dict:
        body = {"scenario_id": scenario_id, "agent_version": agent_version}
        return await self._post("/dev/evaluate", body, key)

    async def dev_add_fault(
        self, hook: FaultHook, type: str, *, params: dict | None = None, count: int | None = None
    ) -> dict:
        _check_enum("fault_hook", hook)
        body = {"hook": hook, "type": type, "params": params, "count": count}
        return await self._post("/dev/faults", body, None)

    async def dev_list_faults(self) -> Any:
        return await self._get("/dev/faults")

    async def dev_delete_fault(self, fault_id: str) -> Any:
        return (await self.request("DELETE", f"/dev/faults/{fault_id}")).data

    async def scenarios(self) -> Any:
        return await self._get("/scenarios")

    async def scenario(self, scenario_id: str) -> dict:
        return await self._get(f"/scenarios/{scenario_id}")
