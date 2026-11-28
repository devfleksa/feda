"""Smoke test against the sandbox: checks the key, the run clock and the client.

Usage:  uv run python scripts/smoke.py
Run it twice a few minutes apart and compare clock.now to measure run-clock speed
(record the result in docs/challenge/api-notes.md -> Discovered behaviour).
Read-only: only GET requests.
"""

import asyncio
import json
import sys
import time

from gc_agent.api import ApiError, ApiResponse, SandboxClient
from gc_agent.config import get_settings


def show(method: str, path: str, result, elapsed: float) -> None:
    if isinstance(result, ApiResponse):
        print(
            f"{method} {path} -> {result.status} ({elapsed * 1000:.0f} ms, rid={result.request_id})"
        )
    else:
        print(f"{method} {path} -> {result.status} {result.code} ({elapsed * 1000:.0f} ms)")


async def main() -> int:
    s = get_settings()
    if not s.sandbox_api_key:
        print("SANDBOX_API_KEY is empty: create an agent key (Developer Workspace) in .env")
        return 1

    async with SandboxClient.from_settings(s, on_response=show) as api:
        try:
            print(json.dumps(await api.me(), indent=2, ensure_ascii=False))
            print(json.dumps(await api.current_run(), indent=2, ensure_ascii=False))
            leads = await api.list_leads()
            print(f"leads: {len(leads)}")
            if leads:
                lead, etag = await api.get_lead_with_etag(leads[0]["id"])
                print(f"first lead (etag={etag}):")
                print(json.dumps(lead, indent=2, ensure_ascii=False))
            page = await api.events(limit=5)
            print(f"events page: {len(page.get('data', []))} items, keys={sorted(page)}")
        except ApiError as e:
            print(f"FAILED: {e}")
            return 1
        print(f"rate-limit: {api.last_rate_limit}  business-version: {api.last_business_version}")
    print(f"local wall clock (UTC): {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
