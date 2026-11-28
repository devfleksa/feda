"""The run clock. Campaigns, quote/hold expiry and follow-ups are all judged on it,
never on the wall clock. ``GET /runs/current`` → ``clock.now``; between reads we
advance it with a monotonic timer (dev runs: ``mode: real``)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from gc_agent.policy.context import parse_time


class RunClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._base = now or datetime.now(UTC)
        self._mono = time.monotonic()

    def set(self, now: datetime) -> None:
        self._base, self._mono = now, time.monotonic()

    def set_from_run(self, run: dict) -> None:
        now = parse_time(((run or {}).get("clock") or {}).get("now"))
        if now:
            self.set(now)

    def now(self) -> datetime:
        return self._base + timedelta(seconds=time.monotonic() - self._mono)

    def iso(self, dt: datetime | None = None) -> str:
        return (
            (dt or self.now())
            .astimezone(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )


class FixedClock(RunClock):
    """For tests: only moves when told to."""

    def now(self) -> datetime:
        return self._base

    def advance(self, seconds: float) -> None:
        self._base += timedelta(seconds=seconds)
