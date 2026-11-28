"""Smoke test against the sandbox: checks the key and prints the run clock.

Usage:  uv run python scripts/smoke.py
Run it twice a few minutes apart and compare clock.now to measure run-clock speed
(record the result in docs/challenge/api-notes.md -> Discovered behaviour).
Read-only: only GET requests.
"""

import json
import sys
import time

import httpx

from gc_agent.config import get_settings


def main() -> int:
    s = get_settings()
    if not s.sandbox_api_key:
        print("SANDBOX_API_KEY is empty: create an agent key (Developer Workspace) in .env")
        return 1

    headers = {"Authorization": f"Bearer {s.sandbox_api_key}"}
    with httpx.Client(base_url=s.sandbox_api_base_url, headers=headers, timeout=20) as client:
        for path in ("/me", "/runs/current"):
            t0 = time.monotonic()
            r = client.get(path)
            ms = (time.monotonic() - t0) * 1000
            rate = {k: v for k, v in r.headers.items() if k.lower().startswith("x-ratelimit")}
            print(f"\nGET {path} -> {r.status_code} ({ms:.0f} ms)")
            print(
                f"  request-id: {r.headers.get('x-request-id')}  "
                f"business-version: {r.headers.get('x-business-version')}"
            )
            if rate:
                print(f"  rate-limit: {rate}")
            try:
                print(json.dumps(r.json(), indent=2, ensure_ascii=False))
            except ValueError:
                print(r.text[:2000])
            if r.status_code >= 400:
                return 1
    print(f"\nlocal wall clock (UTC): {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
