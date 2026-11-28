"""Typed client for the sandbox REST API.

Owns: Bearer auth, base URL, retries on retryable errors honouring Retry-After
(429 RATE_LIMITED / TEAM_BUSY, 503), a concurrency cap, deterministic
Idempotency-Key generation, and logging of X-Request-Id / X-RateLimit-* headers.
Does NOT make business decisions."""

# TODO: implement. See docs/architecture/overview.md
