# Worklog: Ahmet (Programmer 2)

## 2026-11-29 01:00
**Did:**
- Research write-up: `docs/research/personas-and-data.md`. It covers how the sandbox personas and grading likely work, which public sources match, and what that means for the agent.
- On `sendag`, with no overlap with the orchestrator or the guard:
  - playbook cards (`brain/cards.py`)
  - offer optimizer (`brain/offer.py`)
  - intent eval set (56 TR/EN cases)
  - persona grid (576 personas, 0 violations)
  - CI
- EXP-001: the lexical opt-out has recall 1.0, but it produces 2 false positives and makes the scope too broad in 2 cases (it blocks email when the customer asked to be emailed).
- A working end-to-end brain and orchestrator is kept **locally** on `sendag-brain-proposal` (extract, decide, compose, agent loop, `run_eval`, 5 e2e tests). It is a reference for fleksa's orchestrator, not pushed.

**Next:** wire Osman's `playbook.yaml` into the cards and offer, and run the evals once the agent runs live.

**Blocked / need from teammate:** fleksa: do you want the brain/orchestrator proposal as a draft PR?

## 2026-11-28 18:26
**Did:**
- Read the repo docs (AGENTS.md, the architecture overview, ADR-0002 to ADR-0005, api-notes, scenarios). Synced to `main` b09c133, which adds `docs/challenge/knowledge/`.
- Researched techniques for the brain and the guard. Ideas to propose for the architecture:
  - Choose the offer in code: segment → tier, stock check, cheapest eligible campaign.
  - Keyword opt-out safety net (TR/EN) alongside the LLM extract.
  - A price parser in the guard that handles formats like `$231.20` and `1.250 TL`.
  - A guard that repairs drafts (wrong price → the quoted price; guarantee → "you can apply") instead of only blocking them.
  - Treat "no sale" outcomes as valid: eligibility request, matchmaking request, follow-up task.
  - A slot checklist and belief tracking in `lead_memory`.
  - A red-team persona and property tests in `evals/`.

**Next:** agree on folder ownership with Programmer 1, then pick up the first task in my area.

**Blocked / need from teammate:** the ownership split (AGENTS.md → "How we work"), and the Programmer 1 name for the Team table in AGENTS.md.

**Learned about the API:** nothing new beyond `docs/challenge/api-notes.md`.
