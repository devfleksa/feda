# ADR-0001: Record decisions as ADRs

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Two people build this in parallel, often with AI coding tools, in under 24 hours. Decisions made in chat or in someone's head get lost, and shared status files cause merge conflicts.

## Decision

Every non-obvious decision is a numbered file in `docs/architecture/decisions/`, copied from `0000-template.md`. A new ADR starts as `Proposed`, and the teammate accepts or rejects it. Accepted ADRs are never rewritten; a new ADR supersedes them. Experiments, worklogs and ADRs are all one file per item (see `docs/README.md`).

## Consequences

- Context survives across people and AI sessions (`AGENTS.md` points here).
- There is a small writing overhead, so keep ADRs short.
