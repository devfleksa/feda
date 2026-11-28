# Evals (ADR-0005)

How we measure the agent. Results feed `docs/experiments/`.

- **Sandbox harness** (to build): reset or create a dev run → run the agent → optionally arm faults
  (`POST /dev/faults`) → `POST /dev/evaluate` with `agent_version` → save per-assertion results
  to `reports/` and the `eval_results` table.
- **`mock_sandbox/`**: thin local mock of key endpoints with scripted personas for unit tests and
  offline work. Not a full simulator.
- **`reports/`**: summarised results (commit them). Raw dumps go to `reports/raw/` (gitignored).
