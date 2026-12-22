"""SQLite repositories for tickets, runs, events, drafts, approvals, decisions and the
simulated outbox.

The LangGraph checkpoint lives in a *separate* database; this one is the
application's system of record that the API reads. Idempotency is enforced by
schema constraints, not just application checks:

* ``runs.idempotency_key`` and ``decisions.idempotency_key`` are UNIQUE.
* ``outcomes.run_id`` is the PRIMARY KEY, so a run can have at most one simulated
  outcome no matter how many times a finalising node is re-executed.
* ``draft_revisions`` and ``approvals`` use deterministic keys with INSERT OR IGNORE so
  node re-execution after a resume is harmless.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from supportops.domain.models import Customer, Ticket

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, from_email TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL REFERENCES tickets(id),
    status TEXT NOT NULL,
    provider TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    idempotency_key TEXT UNIQUE,
    category TEXT, priority TEXT, risk_level TEXT, route TEXT, uncertainty TEXT, required_role TEXT,
    draft_version INTEGER NOT NULL DEFAULT 0,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    est_cost_usd REAL,
    error_code TEXT, error_message TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_ticket ON runs(ticket_id, created_at);
CREATE TABLE IF NOT EXISTS run_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    node TEXT NOT NULL, status TEXT NOT NULL,
    started_at TEXT NOT NULL, elapsed_ms REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS run_events_run ON run_events(run_id, id);
CREATE TABLE IF NOT EXISTS draft_revisions (
    run_id TEXT NOT NULL REFERENCES runs(id),
    version INTEGER NOT NULL,
    mode TEXT NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
    validation TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, version)
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    draft_version INTEGER NOT NULL,
    required_role TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    approval_id TEXT NOT NULL REFERENCES approvals(id),
    idempotency_key TEXT NOT NULL UNIQUE,
    action TEXT NOT NULL, reviewer_name TEXT NOT NULL, reviewer_role TEXT NOT NULL,
    draft_version INTEGER NOT NULL, note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    ticket_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    draft_version INTEGER,
    customer_message TEXT,
    actions TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

RUN_COLUMNS = (
    "status",
    "category",
    "priority",
    "risk_level",
    "route",
    "uncertainty",
    "required_role",
    "draft_version",
    "llm_calls",
    "est_cost_usd",
    "error_code",
    "error_message",
)


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Repository:
    """Thin data-access layer. One short-lived connection per operation (WAL mode),
    which is safe across the API thread pool and the background worker threads."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_lock = threading.Lock()
        with self._init_lock, self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:  # commits on success, rolls back on exception
                yield conn
        finally:
            conn.close()

    def ping(self) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT 1").fetchone()
        return bool(row and row[0] == 1)

    # -- seed data -----------------------------------------------------------------
    def replace_seed_data(self, customers: list[Customer], tickets: list[Ticket]) -> None:
        """Reset all state and load fixtures. Used by the seed command only."""
        with self.connect() as conn:
            for table in (
                "outcomes",
                "decisions",
                "approvals",
                "draft_revisions",
                "run_events",
                "runs",
                "tickets",
                "customers",
            ):
                conn.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
            conn.executemany(
                "INSERT INTO customers (id, email, data) VALUES (?, ?, ?)",
                [(c.id, c.email.lower(), c.model_dump_json()) for c in customers],
            )
            conn.executemany(
                "INSERT INTO tickets (id, from_email, created_at, data) VALUES (?, ?, ?, ?)",
                [(t.id, t.from_email.lower(), t.created_at.isoformat(), t.model_dump_json()) for t in tickets],
            )

    def counts(self) -> dict[str, int]:
        with self.connect() as conn:
            return {
                "tickets": conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
                "customers": conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0],
                "runs": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            }

    def list_tickets(self) -> list[Ticket]:
        with self.connect() as conn:
            rows = conn.execute("SELECT data FROM tickets ORDER BY created_at DESC, id DESC").fetchall()
        return [Ticket.model_validate_json(r["data"]) for r in rows]

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return Ticket.model_validate_json(row["data"]) if row else None

    def tickets_from(self, email: str) -> list[Ticket]:
        with self.connect() as conn:
            rows = conn.execute("SELECT data FROM tickets WHERE from_email = ?", (email.lower(),)).fetchall()
        return [Ticket.model_validate_json(r["data"]) for r in rows]

    def customer_by_email(self, email: str) -> Customer | None:
        with self.connect() as conn:
            row = conn.execute("SELECT data FROM customers WHERE email = ?", (email.lower(),)).fetchone()
        return Customer.model_validate_json(row["data"]) if row else None

    # -- runs ----------------------------------------------------------------------
    def create_run(
        self, run_id: str, ticket_id: str, provider: str, trace_id: str, idempotency_key: str | None
    ) -> None:
        now = utcnow()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO runs (id, ticket_id, status, provider, trace_id, idempotency_key, created_at, updated_at) "
                "VALUES (?, ?, 'queued', ?, ?, ?, ?, ?)",
                (run_id, ticket_id, provider, trace_id, idempotency_key, now, now),
            )

    def run_by_idempotency_key(self, key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE idempotency_key = ?", (key,)).fetchone()
        return dict(row) if row else None

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def runs_for_ticket(self, ticket_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs WHERE ticket_id = ? ORDER BY created_at DESC", (ticket_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_runs_by_ticket(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT r.* FROM runs r JOIN (SELECT ticket_id, MAX(created_at) AS m FROM runs GROUP BY ticket_id) x "
                "ON r.ticket_id = x.ticket_id AND r.created_at = x.m"
            ).fetchall()
        return {r["ticket_id"]: dict(r) for r in rows}

    def runs_with_status(self, *statuses: str) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in statuses)
        with self.connect() as conn:
            rows = conn.execute(f"SELECT * FROM runs WHERE status IN ({placeholders})", statuses).fetchall()  # noqa: S608
        return [dict(r) for r in rows]

    def update_run(self, run_id: str, *, expect_status: str | None = None, **fields: Any) -> bool:
        """Update whitelisted columns; with ``expect_status`` this is a compare-and-set."""
        unknown = set(fields) - set(RUN_COLUMNS)
        if unknown:
            raise ValueError(f"Unknown run columns: {unknown}")
        assignments = ", ".join(f"{k} = ?" for k in fields) + ", updated_at = ?"
        params: list[Any] = [*fields.values(), utcnow(), run_id]
        sql = f"UPDATE runs SET {assignments} WHERE id = ?"  # noqa: S608 - columns whitelisted above
        if expect_status is not None:
            sql += " AND status = ?"
            params.append(expect_status)
        with self.connect() as conn:
            return conn.execute(sql, params).rowcount == 1

    # -- events --------------------------------------------------------------------
    def add_event(
        self, run_id: str, node: str, status: str, started_at: str, elapsed_ms: float, detail: dict[str, Any]
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO run_events (run_id, node, status, started_at, elapsed_ms, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, node, status, started_at, elapsed_ms, json.dumps(detail, default=str)),
            )

    def events(self, run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM run_events WHERE run_id = ? AND id > ? ORDER BY id", (run_id, after_id)
            ).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]

    # -- drafts --------------------------------------------------------------------
    def add_draft(
        self, run_id: str, version: int, mode: str, author: str, body: str, validation: dict[str, Any]
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO draft_revisions (run_id, version, mode, author, body, validation, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, version, mode, author, body, json.dumps(validation), utcnow()),
            )

    def drafts(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM draft_revisions WHERE run_id = ? ORDER BY version", (run_id,)).fetchall()
        return [{**dict(r), "validation": json.loads(r["validation"])} for r in rows]

    # -- approvals & decisions -------------------------------------------------------
    def ensure_approval(self, approval_id: str, run_id: str, draft_version: int, required_role: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE approvals SET status = 'superseded', resolved_at = ? WHERE run_id = ? AND status = 'pending' AND id != ?",
                (utcnow(), run_id, approval_id),
            )
            conn.execute(
                "INSERT OR IGNORE INTO approvals (id, run_id, draft_version, required_role, status, created_at) "
                "VALUES (?, ?, ?, ?, 'pending', ?)",
                (approval_id, run_id, draft_version, required_role, utcnow()),
            )

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return dict(row) if row else None

    def pending_approval(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE run_id = ? AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        return dict(row) if row else None

    def record_decision(
        self,
        *,
        run_id: str,
        approval_id: str,
        idempotency_key: str,
        action: str,
        reviewer_name: str,
        reviewer_role: str,
        draft_version: int,
        note: str | None,
    ) -> bool:
        """Claim the approval and store the decision atomically.

        Returns False if the approval was no longer pending (a concurrent or stale
        decision won). Raises ``sqlite3.IntegrityError`` on a duplicate idempotency key.
        """
        now = utcnow()
        with self.connect() as conn:
            claimed = conn.execute(
                "UPDATE approvals SET status = 'resolved', resolved_at = ? WHERE id = ? AND status = 'pending'",
                (now, approval_id),
            ).rowcount
            if claimed != 1:
                return False
            conn.execute(
                "INSERT INTO decisions (run_id, approval_id, idempotency_key, action, reviewer_name, reviewer_role, "
                "draft_version, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, approval_id, idempotency_key, action, reviewer_name, reviewer_role, draft_version, note, now),
            )
        return True

    def decision_by_key(self, key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM decisions WHERE idempotency_key = ?", (key,)).fetchone()
        return dict(row) if row else None

    def decisions(self, run_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM decisions WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # -- simulated outbox ------------------------------------------------------------
    def record_outcome(
        self,
        *,
        run_id: str,
        ticket_id: str,
        kind: str,
        draft_version: int | None,
        customer_message: str | None,
        actions: list[str],
        decided_by: str,
    ) -> bool:
        """Returns False when an outcome already exists for this run (idempotent no-op)."""
        with self.connect() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO outcomes (run_id, ticket_id, kind, draft_version, customer_message, actions, decided_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, ticket_id, kind, draft_version, customer_message, json.dumps(actions), decided_by, utcnow()),
            ).rowcount
        return inserted == 1

    def outcome(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM outcomes WHERE run_id = ?", (run_id,)).fetchone()
        return {**dict(row), "actions": json.loads(row["actions"])} if row else None

    def outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM outcomes ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "actions": json.loads(r["actions"])} for r in rows]
