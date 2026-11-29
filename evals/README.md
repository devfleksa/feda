# Evals (ADR-0005)

We measure the agent on sandbox **dev runs**, scored by the organizers' own `/dev/evaluate`
assertions. Results feed `docs/experiments/`.

## How to run

```bash
uv run gc-agent --minutes 30 --idle-exit 120 --evaluate   # run the agent, then POST /dev/evaluate
uv run python scripts/trace_report.py                     # Markdown trace of the latest run
uv run python scripts/replay_extract.py --prompt extract.v3   # re-run logged extract inputs on a prompt
```

`--evaluate` writes `reports/evaluate-<run8>-<GC_AGENT_VERSION>.json` and the per-assertion
rows to the `eval_results` table. Set `GC_AGENT_VERSION` so runs are told apart.

## `reports/`

Committed evidence, named `<kind>-<run8>-<label>`:

- `evaluate-*.json`: raw `/dev/evaluate` response per agent version
- `trace-*.md`: per-lead conversation and engine-decision trace (`scripts/trace_report.py`)
- `replay-*.md`: extract prompt replays (`scripts/replay_extract.py`)
- `results-*.md`, `tests-*.md`: hand-written analysis of a run

Raw dumps go to `reports/raw/` (gitignored). Offline tests use in-test fakes, not a mock server.
