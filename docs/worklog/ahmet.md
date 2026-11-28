# Worklog: Ahmet (Programmer 2)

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
