# ADR-0005: Evaluate on sandbox dev runs; keep only a thin local mock

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

We wanted our own 21-hour simulation to test the agent before using the real API. The sandbox already provides:

- dev runs (up to 5, resettable);
- `POST /dev/evaluate`, which scores the run against the 10 open scenarios;
- `POST /dev/faults` for fault injection;
- `POST /dev/customer-approval`.

About 23 hours remain before the code freeze.

## Decision

- **Primary eval:** an `evals/` harness that resets a dev run, runs the agent, optionally arms faults, calls `/dev/evaluate` with `agent_version`, and stores per-assertion results. Each improvement gets an experiment file in `docs/experiments/`.
- **Thin local mock** (`evals/mock_sandbox/`): a few key endpoints with scripted personas, used for unit tests and offline work so we don't burn quota.
- No full time-scaled local simulator.

*(Amended 2026-11-29: the thin local mock was never built and `evals/mock_sandbox/` was removed. Unit and flow tests use in-test fakes (`FakeSandbox` in `agent/tests/test_engine_flow.py` and `test_orchestrator.py`). The harness is `gc-agent --evaluate`, which calls `/dev/evaluate` and writes `evals/reports/evaluate-*.json` plus the `eval_results` table.)*

## Consequences

- Our eval numbers are the organizers' own assertions, which is credible evidence for the Eval track.
- Dev runs use real quota, so batch them sensibly.
- `/dev/customer-approval` results are marked `approval_source: dev_helper`. We must also prove the real approval flow.
