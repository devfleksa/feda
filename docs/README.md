# Docs

This is everything we know and everything we decided. If it isn't written here, assume your teammate doesn't know it.

## Index

| Folder | What | Who edits |
|---|---|---|
| [`challenge/`](challenge/) | Facts from the organizers: [brief](challenge/brief.md), [scenarios](challenge/scenarios.md), [API notes](challenge/api-notes.md), [knowledge/](challenge/knowledge/) (one file per topic: event, tickets, campaigns, agenda, policies, FAQ, leads; raw UI text in `knowledge/raw/`), `openapi.json` snapshot, `presentation.pdf` | Anyone, and keep it factual. Cite the source |
| [`architecture/`](architecture/) | [overview](architecture/overview.md) (living) + [decisions/](architecture/decisions/) (ADRs) | Overview: anyone. ADRs: author, then immutable |
| [`experiments/`](experiments/) | One file per measured change (eval-track evidence) | Author |
| [`worklog/`](worklog/) | One file per person: what I did, what's next, blockers | Only its owner |
| [`submission/`](submission/) | One-pager, known limitations, demo script, deliverables checklist | Shared, near the end |

## Rules of the doc system

These exist so two people never edit the same file at the same time.

1. **One item = one file.** An ADR, an experiment or a worklog gets its own file. Don't put status in a shared file.
2. **Decisions → ADR.** Anything a teammate would otherwise ask "why did we do it this way?" about goes in an ADR. Copy [`decisions/0000-template.md`](architecture/decisions/0000-template.md), take the next number, and set the status to `Proposed`. The other person flips it to `Accepted` or comments. Never rewrite an accepted ADR: write a new one that says `Supersedes ADR-000X`.
3. **Measured change → experiment.** Copy [`experiments/EXP-000-template.md`](experiments/EXP-000-template.md). Record the hypothesis, the change, the agent version, the before/after `/dev/evaluate` results and the conclusion. This is our evidence for the *Evaluation-Driven Agent Improvement* track.
4. **API surprises → `challenge/api-notes.md`.** If the sandbox behaves in a way the spec doesn't say (event types, clock speed, quota numbers), add it under the right heading with the date and how you found it.
5. **Worklog.** Append to `worklog/<your-name>.md` at the start and end of each work block (format in [`worklog/README.md`](worklog/README.md)). Read your teammate's before you start.
6. **Facts vs. guesses.** In `challenge/`, mark anything unverified as **(unverified)**.
