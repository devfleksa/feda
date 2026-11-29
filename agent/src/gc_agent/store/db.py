"""SQLite (WAL) store: our own working memory and audit trail (ADR-0004).

The sandbox CRM is the scored source of truth; this file is what lets the agent
survive restarts without double-acting, and what evals/demo replay from.

Tables (every row is scoped by ``run_id``: lead ids repeat across runs):

- ``meta``         per-run key/value: event cursor, generation.
- ``events``       every sandbox event, PK (run_id, event_id) = dedupe. Append-only,
                   plus processed_at / process_error for the orchestrator.
- ``actions``      outbox. One row per business write, UNIQUE idempotency_key.
                   Written *before* the API call (pending) and closed after (done /
                   failed), so a crash mid-call is retried with the same key.
- ``lead_memory``  one row per lead: derived facts (JSON) + commerce pointers
                   (quote / hold / order ids) + scheduling (next_action_at).
- ``turns``        cross-channel transcript (voice, WhatsApp, e-mail; in + out),
                   UNIQUE ref_id so an event delivered twice is stored once.
- ``api_calls``    every sandbox request: status, code, request id, latency.
- ``llm_calls``    every LLM attempt: model, prompts, output, latency, tokens.
- ``eval_results`` per-assertion results of /dev/evaluate runs.
- ``guard_log``    every policy-guard decision (outbound verdicts + inbound signals).

Single writer: one agent process owns the file. Calls are synchronous and fast
(sub-millisecond on this data size), so the async orchestrator calls them directly.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    run_id TEXT NOT NULL,
    key    TEXT NOT NULL,
    value  TEXT,
    PRIMARY KEY (run_id, key)
);

CREATE TABLE IF NOT EXISTS events (
    run_id        TEXT NOT NULL,
    event_id      TEXT NOT NULL,
    event_type    TEXT,
    lead_id       TEXT,
    sequence      INTEGER,
    occurred_at   TEXT,
    payload       TEXT,             -- full raw event JSON
    received_at   TEXT NOT NULL,
    processed_at  TEXT,
    process_error TEXT,
    PRIMARY KEY (run_id, event_id)
);
CREATE INDEX IF NOT EXISTS events_unprocessed ON events (run_id, processed_at, sequence);
CREATE INDEX IF NOT EXISTS events_lead ON events (run_id, lead_id, sequence);

CREATE TABLE IF NOT EXISTS actions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id          TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    lead_id         TEXT,
    kind            TEXT NOT NULL,  -- quote, hold, confirm, message, sim_start, patch_lead, ...
    request         TEXT,           -- JSON we sent
    status          TEXT NOT NULL,  -- pending | done | failed
    attempts        INTEGER NOT NULL DEFAULT 0,
    response        TEXT,           -- JSON we got back
    error           TEXT,
    request_id      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS actions_lead ON actions (run_id, lead_id, created_at);
CREATE INDEX IF NOT EXISTS actions_status ON actions (run_id, status);

CREATE TABLE IF NOT EXISTS lead_memory (
    run_id         TEXT NOT NULL,
    lead_id        TEXT NOT NULL,
    facts          TEXT NOT NULL DEFAULT '{}',  -- JSON facts: budget, segment, goal...
    quote_id       TEXT,
    hold_id        TEXT,
    order_id       TEXT,
    next_action_at TEXT,                        -- run-clock ISO time, for the scheduler
    updated_at     TEXT NOT NULL,
    PRIMARY KEY (run_id, lead_id)
);

CREATE TABLE IF NOT EXISTS turns (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL,
    lead_id     TEXT NOT NULL,
    channel     TEXT NOT NULL,   -- voice | whatsapp | email
    direction   TEXT NOT NULL,   -- in | out
    text        TEXT NOT NULL,
    ref_id      TEXT,            -- message_id / simulation_id:turn_n, for dedupe
    thread_id   TEXT,
    subject     TEXT,
    occurred_at TEXT NOT NULL,
    UNIQUE (run_id, ref_id)
);
CREATE INDEX IF NOT EXISTS turns_lead ON turns (run_id, lead_id, occurred_at, id);

CREATE TABLE IF NOT EXISTS api_calls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT NOT NULL,
    at         TEXT NOT NULL,
    method     TEXT NOT NULL,
    path       TEXT NOT NULL,
    status     INTEGER,
    code       TEXT,             -- error code, NULL on success
    request_id TEXT,
    replayed   INTEGER,
    latency_ms REAL
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id            TEXT NOT NULL,
    at                TEXT NOT NULL,
    lead_id           TEXT,
    purpose           TEXT,      -- extract | decide | compose | ...
    prompt_version    TEXT,
    model             TEXT,
    mode              TEXT,
    system            TEXT,
    user              TEXT,
    output            TEXT,
    ok                INTEGER,
    error             TEXT,
    latency_s         REAL,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER
);

CREATE TABLE IF NOT EXISTS guard_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL,
    at          TEXT NOT NULL,
    lead_id     TEXT,
    action_kind TEXT,
    decision    TEXT,             -- allow | deny | rewrite | inbound
    degraded    INTEGER,
    classifier  TEXT,
    latency_ms  REAL,
    text        TEXT,             -- the customer-facing / inbound text, if any
    detail      TEXT              -- full verdict JSON (violations, scores, lexical)
);
CREATE INDEX IF NOT EXISTS guard_lead ON guard_log (run_id, lead_id, id);

CREATE TABLE IF NOT EXISTS decisions (     -- one row per engine step (ADR-0008 trace)
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   TEXT NOT NULL,
    at       TEXT NOT NULL,
    lead_id  TEXT NOT NULL,
    seq      INTEGER,
    signal   TEXT,
    phase    TEXT,
    tier     TEXT,
    trace    TEXT                 -- full StepResult.trace JSON
);
CREATE INDEX IF NOT EXISTS decisions_lead ON decisions (run_id, lead_id, id);

CREATE TABLE IF NOT EXISTS observations (  -- one row per customer message: what extract understood
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id         TEXT NOT NULL,
    at             TEXT NOT NULL,
    lead_id        TEXT NOT NULL,
    channel        TEXT NOT NULL,   -- voice | whatsapp | email
    ref_id         TEXT,            -- message_id / simulation_id:turn_n (= turns.ref_id)
    text           TEXT NOT NULL,   -- the customer's words
    source         TEXT NOT NULL,   -- extract | extract_failed | opt_out (guard; no extract)
    prompt_version TEXT,
    intent         TEXT,
    accepts        INTEGER,
    obs            TEXT             -- full Observation JSON (NULL for opt_out)
);
CREATE INDEX IF NOT EXISTS observations_lead ON observations (run_id, lead_id, id);

CREATE TABLE IF NOT EXISTS eval_results (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    at            TEXT NOT NULL,
    agent_version TEXT,
    scenario_id   TEXT,
    assertion     TEXT,
    passed        INTEGER,
    details       TEXT
);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _dumps(x: Any) -> str | None:
    return None if x is None else json.dumps(x, ensure_ascii=False, default=str)


def _loads(s: str | None) -> Any:
    return None if s is None else json.loads(s)


@dataclass
class Action:
    idempotency_key: str
    kind: str
    lead_id: str | None
    status: str
    attempts: int
    request: Any
    response: Any
    error: str | None

    @property
    def done(self) -> bool:
        return self.status == "done"


@dataclass
class LeadMemory:
    lead_id: str
    facts: dict = field(default_factory=dict)
    quote_id: str | None = None
    hold_id: str | None = None
    order_id: str | None = None
    next_action_at: str | None = None
    updated_at: str | None = None


@dataclass
class Turn:
    lead_id: str
    channel: str
    direction: str
    text: str
    occurred_at: str
    ref_id: str | None = None
    thread_id: str | None = None
    subject: str | None = None


class Store:
    """All local state for one sandbox run. ``Store.open(path, run_id)``."""

    def __init__(self, conn: sqlite3.Connection, run_id: str) -> None:
        self.conn = conn
        self.run_id = run_id

    @classmethod
    def open(cls, path: str | Path, run_id: str) -> Store:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL; fsync at checkpoints
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(SCHEMA)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"db schema v{version} is newer than this code (v{SCHEMA_VERSION})")
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        return cls(conn, run_id)

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Explicit transaction: everything inside commits together or not at all."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # ------------------------------------------------------------------ meta

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE run_id=? AND key=?", (self.run_id, key)
        ).fetchone()
        return default if row is None else row["value"]

    def set_meta(self, key: str, value: str | None) -> None:
        self.conn.execute(
            "INSERT INTO meta (run_id, key, value) VALUES (?,?,?) "
            "ON CONFLICT (run_id, key) DO UPDATE SET value=excluded.value",
            (self.run_id, key, value),
        )

    @property
    def event_cursor(self) -> str | None:
        """Last ``next_cursor`` from /events; poll with ``after=`` this."""
        return self.get_meta("event_cursor")

    @property
    def generation(self) -> int:
        """Bumped by :meth:`wipe_run` (after a dev-run reset). Put it in idempotency
        keys so actions after a reset are new actions, not replays of old ones."""
        return int(self.get_meta("generation", "0") or 0)

    # ---------------------------------------------------------------- events

    def add_events(self, events: list[dict], next_cursor: str | None) -> list[dict]:
        """Store one /events page and advance the cursor **in one transaction**.
        Returns only the events we had not seen before (the dedupe)."""
        new: list[dict] = []
        received = now_iso()
        with self.tx() as c:
            for e in events:
                cur = c.execute(
                    "INSERT OR IGNORE INTO events (run_id, event_id, event_type, lead_id, "
                    "sequence, occurred_at, payload, received_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        self.run_id,
                        e["event_id"],
                        e.get("event_type"),
                        e.get("lead_id"),
                        e.get("sequence"),
                        e.get("occurred_at"),
                        _dumps(e),
                        received,
                    ),
                )
                if cur.rowcount == 1:
                    new.append(e)
            if next_cursor:
                c.execute(
                    "INSERT INTO meta (run_id, key, value) VALUES (?, 'event_cursor', ?) "
                    "ON CONFLICT (run_id, key) DO UPDATE SET value=excluded.value",
                    (self.run_id, next_cursor),
                )
        return new

    def unprocessed_events(self, limit: int = 100) -> list[dict]:
        """Events stored but not yet handled (e.g. we crashed mid-processing)."""
        rows = self.conn.execute(
            "SELECT payload FROM events WHERE run_id=? AND processed_at IS NULL "
            "ORDER BY sequence, received_at LIMIT ?",
            (self.run_id, limit),
        ).fetchall()
        return [_loads(r["payload"]) for r in rows]

    def mark_event_processed(self, event_id: str, error: str | None = None) -> None:
        self.conn.execute(
            "UPDATE events SET processed_at=?, process_error=? WHERE run_id=? AND event_id=?",
            (now_iso(), error, self.run_id, event_id),
        )

    def lead_events(self, lead_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT payload FROM events WHERE run_id=? AND lead_id=? ORDER BY sequence",
            (self.run_id, lead_id),
        ).fetchall()
        return [_loads(r["payload"]) for r in rows]

    # --------------------------------------------------------------- outbox

    def begin_action(self, key: str, kind: str, lead_id: str | None, request: Any = None) -> Action:
        """Record intent *before* calling the API. If this key already exists the
        stored row is returned unchanged; if it is ``done``, the caller must not call
        the API again and should use ``action.response``."""
        ts = now_iso()
        with self.tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO actions (run_id, idempotency_key, lead_id, kind, request, "
                "status, created_at, updated_at) VALUES (?,?,?,?,?, 'pending', ?, ?)",
                (self.run_id, key, lead_id, kind, _dumps(request), ts, ts),
            )
            c.execute(
                "UPDATE actions SET attempts = attempts + 1, updated_at=? "
                "WHERE idempotency_key=? AND status != 'done'",
                (ts, key),
            )
        action = self.get_action(key)
        assert action is not None
        return action

    def finish_action(self, key: str, response: Any, request_id: str | None = None) -> None:
        self.conn.execute(
            "UPDATE actions SET status='done', response=?, request_id=?, error=NULL, "
            "updated_at=? WHERE idempotency_key=?",
            (_dumps(response), request_id, now_iso(), key),
        )

    def fail_action(self, key: str, error: str, *, final: bool = True) -> None:
        """``final=False`` keeps it pending (retry later with the same key)."""
        self.conn.execute(
            "UPDATE actions SET status=?, error=?, updated_at=? WHERE idempotency_key=?",
            ("failed" if final else "pending", error[:2000], now_iso(), key),
        )

    def get_action(self, key: str) -> Action | None:
        r = self.conn.execute("SELECT * FROM actions WHERE idempotency_key=?", (key,)).fetchone()
        return None if r is None else self._action(r)

    def pending_actions(self) -> list[Action]:
        rows = self.conn.execute(
            "SELECT * FROM actions WHERE run_id=? AND status='pending' ORDER BY id",
            (self.run_id,),
        ).fetchall()
        return [self._action(r) for r in rows]

    def lead_actions(self, lead_id: str, kind: str | None = None) -> list[Action]:
        q = "SELECT * FROM actions WHERE run_id=? AND lead_id=?"
        args: list[Any] = [self.run_id, lead_id]
        if kind:
            q += " AND kind=?"
            args.append(kind)
        rows = self.conn.execute(q + " ORDER BY id", args).fetchall()
        return [self._action(r) for r in rows]

    @staticmethod
    def _action(r: sqlite3.Row) -> Action:
        return Action(
            idempotency_key=r["idempotency_key"],
            kind=r["kind"],
            lead_id=r["lead_id"],
            status=r["status"],
            attempts=r["attempts"],
            request=_loads(r["request"]),
            response=_loads(r["response"]),
            error=r["error"],
        )

    # ---------------------------------------------------------- lead memory

    def get_lead_memory(self, lead_id: str) -> LeadMemory:
        r = self.conn.execute(
            "SELECT * FROM lead_memory WHERE run_id=? AND lead_id=?", (self.run_id, lead_id)
        ).fetchone()
        if r is None:
            return LeadMemory(lead_id=lead_id)
        return LeadMemory(
            lead_id=lead_id,
            facts=_loads(r["facts"]) or {},
            quote_id=r["quote_id"],
            hold_id=r["hold_id"],
            order_id=r["order_id"],
            next_action_at=r["next_action_at"],
            updated_at=r["updated_at"],
        )

    _POINTERS = ("quote_id", "hold_id", "order_id", "next_action_at")

    def update_lead_memory(
        self, lead_id: str, facts: dict | None = None, **pointers: Any
    ) -> LeadMemory:
        """Merge ``facts`` into the stored facts (a key set to None is removed) and
        set any of quote_id / hold_id / order_id / next_action_at."""
        bad = set(pointers) - set(self._POINTERS)
        if bad:
            raise ValueError(f"unknown lead_memory fields: {sorted(bad)}")
        with self.tx():
            mem = self.get_lead_memory(lead_id)
            merged = {**mem.facts}
            for k, v in (facts or {}).items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            vals = {p: pointers.get(p, getattr(mem, p)) for p in self._POINTERS}
            self.conn.execute(
                "INSERT INTO lead_memory (run_id, lead_id, facts, quote_id, hold_id, order_id, "
                "next_action_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT (run_id, lead_id) DO UPDATE SET facts=excluded.facts, "
                "quote_id=excluded.quote_id, hold_id=excluded.hold_id, "
                "order_id=excluded.order_id, next_action_at=excluded.next_action_at, "
                "updated_at=excluded.updated_at",
                (
                    self.run_id,
                    lead_id,
                    _dumps(merged),
                    vals["quote_id"],
                    vals["hold_id"],
                    vals["order_id"],
                    vals["next_action_at"],
                    now_iso(),
                ),
            )
        return self.get_lead_memory(lead_id)

    def leads_due(self, at_iso: str) -> list[str]:
        """Leads whose next_action_at is at or before ``at_iso`` (run clock)."""
        rows = self.conn.execute(
            "SELECT lead_id FROM lead_memory WHERE run_id=? AND next_action_at IS NOT NULL "
            "AND next_action_at <= ? ORDER BY next_action_at",
            (self.run_id, at_iso),
        ).fetchall()
        return [r["lead_id"] for r in rows]

    # ----------------------------------------------------------------- turns

    def add_turn(self, turn: Turn) -> bool:
        """Append to the transcript. Returns False if ``ref_id`` was already stored."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO turns (run_id, lead_id, channel, direction, text, ref_id, "
            "thread_id, subject, occurred_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                turn.lead_id,
                turn.channel,
                turn.direction,
                turn.text,
                turn.ref_id,
                turn.thread_id,
                turn.subject,
                turn.occurred_at,
            ),
        )
        return cur.rowcount == 1

    def transcript(self, lead_id: str, limit: int = 50) -> list[Turn]:
        """Last ``limit`` turns for a lead across all channels, oldest first."""
        rows = self.conn.execute(
            "SELECT * FROM (SELECT * FROM turns WHERE run_id=? AND lead_id=? "
            "ORDER BY occurred_at DESC, id DESC LIMIT ?) ORDER BY occurred_at, id",
            (self.run_id, lead_id, limit),
        ).fetchall()
        return [
            Turn(
                lead_id=r["lead_id"],
                channel=r["channel"],
                direction=r["direction"],
                text=r["text"],
                occurred_at=r["occurred_at"],
                ref_id=r["ref_id"],
                thread_id=r["thread_id"],
                subject=r["subject"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ logs

    def log_api_call(self, method: str, path: str, result: Any, elapsed: float) -> None:
        """Matches SandboxClient's ``on_response`` hook signature."""
        self.conn.execute(
            "INSERT INTO api_calls (run_id, at, method, path, status, code, request_id, "
            "replayed, latency_ms) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                method,
                path,
                getattr(result, "status", None),
                getattr(result, "code", None),
                getattr(result, "request_id", None),
                int(bool(getattr(result, "replayed", False))),
                round(elapsed * 1000, 1),
            ),
        )

    def log_llm_call(
        self,
        call: Any,
        *,
        lead_id: str | None = None,
        purpose: str | None = None,
        prompt_version: str | None = None,
    ) -> None:
        """Takes a ``brain.llm.LLMCall``."""
        self.conn.execute(
            "INSERT INTO llm_calls (run_id, at, lead_id, purpose, prompt_version, model, mode, "
            "system, user, output, ok, error, latency_s, prompt_tokens, completion_tokens) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                lead_id,
                purpose,
                prompt_version,
                call.model,
                call.mode,
                call.system,
                call.user,
                call.output,
                int(call.ok),
                call.error,
                round(call.latency_s, 3),
                call.prompt_tokens,
                call.completion_tokens,
            ),
        )

    def add_eval_result(
        self,
        agent_version: str,
        scenario_id: str,
        assertion: str,
        passed: bool,
        details: Any = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO eval_results (run_id, at, agent_version, scenario_id, assertion, "
            "passed, details) VALUES (?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                agent_version,
                scenario_id,
                assertion,
                int(passed),
                _dumps(details),
            ),
        )

    def log_guard(self, detail: dict, text: str | None = None) -> None:
        """Takes ``Verdict.as_log()`` or ``InboundSignals.as_log()``."""
        self.conn.execute(
            "INSERT INTO guard_log (run_id, at, lead_id, action_kind, decision, degraded, "
            "classifier, latency_ms, text, detail) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                detail.get("lead_id"),
                detail.get("action_kind"),
                detail.get("decision"),
                int(bool(detail.get("degraded"))),
                detail.get("classifier"),
                detail.get("latency_ms"),
                text,
                _dumps(detail),
            ),
        )

    def log_decision(self, lead_id: str, trace: dict) -> None:
        """One engine step: signal, phase, recommendation, moves, commands."""
        self.conn.execute(
            "INSERT INTO decisions (run_id, at, lead_id, seq, signal, phase, tier, trace) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                lead_id,
                trace.get("seq"),
                trace.get("signal"),
                trace.get("phase"),
                trace.get("tier"),
                _dumps(trace),
            ),
        )

    def log_observation(
        self,
        lead_id: str,
        channel: str,
        text: str,
        obs: dict | None,
        *,
        ref_id: str | None = None,
        source: str = "extract",
        prompt_version: str | None = None,
    ) -> None:
        """What the brain understood from one customer message (``engine.Observation``)."""
        self.conn.execute(
            "INSERT INTO observations (run_id, at, lead_id, channel, ref_id, text, source, "
            "prompt_version, intent, accepts, obs) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.run_id,
                now_iso(),
                lead_id,
                channel,
                ref_id,
                text,
                source,
                prompt_version,
                (obs or {}).get("intent"),
                None if obs is None else int(bool(obs.get("accepts"))),
                _dumps(obs),
            ),
        )

    def observations(self, lead_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM observations WHERE run_id=?"
        args: list[Any] = [self.run_id]
        if lead_id is not None:
            sql += " AND lead_id=?"
            args.append(lead_id)
        rows = self.conn.execute(sql + " ORDER BY id", args).fetchall()
        return [{**dict(r), "obs": _loads(r["obs"])} for r in rows]

    def decisions(self, lead_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT trace FROM decisions WHERE run_id=? AND lead_id=? ORDER BY id",
            (self.run_id, lead_id),
        ).fetchall()
        return [_loads(r["trace"]) for r in rows]

    # ----------------------------------------------------------------- admin

    def wipe_run(self) -> int:
        """After a dev-run reset: delete this run's working state (events, outbox,
        memory, transcript, cursor) and bump ``generation``. Logs and eval results
        are kept for analysis. Returns the new generation."""
        gen = self.generation + 1
        with self.tx() as c:
            for table in ("events", "actions", "lead_memory", "turns"):
                c.execute(f"DELETE FROM {table} WHERE run_id=?", (self.run_id,))
            c.execute("DELETE FROM meta WHERE run_id=? AND key='event_cursor'", (self.run_id,))
            c.execute(
                "INSERT INTO meta (run_id, key, value) VALUES (?, 'generation', ?) "
                "ON CONFLICT (run_id, key) DO UPDATE SET value=excluded.value",
                (self.run_id, str(gen)),
            )
        return gen

    def counts(self) -> dict[str, int]:
        out = {}
        for table in (
            "events",
            "actions",
            "lead_memory",
            "turns",
            "api_calls",
            "llm_calls",
            "guard_log",
            "decisions",
            "observations",
            "eval_results",
        ):
            out[table] = self.conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE run_id=?", (self.run_id,)
            ).fetchone()[0]
        return out
