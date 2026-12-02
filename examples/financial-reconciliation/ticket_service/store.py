"""SQLite-backed ticket store with an idempotent create operation."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PRIORITIES = ("low", "normal", "high")
REFERENCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
KEY_RE = re.compile(r"^[\x21-\x7e]{8,200}$")  # 8 to 200 printable ASCII characters, no spaces (API-C-08)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
FIELDS = {"reference", "title", "body", "priority"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    reference       TEXT NOT NULL,
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    priority        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tickets_reference_idx ON tickets (reference);
"""


class ValidationError(ValueError):
    pass


class IdempotencyConflict(Exception):
    """The same Idempotency-Key was used with a different payload."""


@dataclass(frozen=True)
class CreateResult:
    ticket: dict[str, Any]
    replayed: bool


def validate_key(key: str | None) -> str:
    if key is None or not KEY_RE.fullmatch(key):
        raise ValidationError("Idempotency-Key must be 8 to 200 printable ASCII characters")
    return key


def normalize(payload: object) -> dict[str, str]:
    """Validate a create request and return it with defaults applied. Unknown fields are rejected."""
    if not isinstance(payload, dict):
        raise ValidationError("body must be a JSON object")
    unknown = sorted(set(payload) - FIELDS)
    if unknown:
        raise ValidationError(f"unknown fields: {unknown}")
    for name in FIELDS & set(payload):
        if not isinstance(payload[name], str):
            raise ValidationError(f"{name} must be a string")
    reference = payload.get("reference", "")
    if not REFERENCE_RE.fullmatch(reference):
        raise ValidationError("reference is required: 1 to 64 characters of letters, digits, . _ : -")
    title = payload.get("title", "")
    if not 1 <= len(title) <= 200 or _CONTROL_RE.search(title) or "\n" in title:
        raise ValidationError("title is required: 1 to 200 characters on one line")
    body = payload.get("body", "")
    if len(body) > 2000 or _CONTROL_RE.search(body):
        raise ValidationError("body must be at most 2000 characters")
    priority = payload.get("priority", "normal")
    if priority not in PRIORITIES:
        raise ValidationError(f"priority must be one of {list(PRIORITIES)}")
    return {"reference": reference, "title": title, "body": body, "priority": priority}


def request_hash(normalized: dict[str, str]) -> str:
    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TicketStore:
    def __init__(self, path: str | Path, clock: Callable[[], datetime] = _utc_now) -> None:
        self._path = str(path)
        self._clock = clock
        self._local = threading.local()
        conn = self._conn()
        conn.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, timeout=10, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            self._local.conn = conn
        return conn

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        return {"id": row["id"], "reference": row["reference"], "title": row["title"], "body": row["body"],
                "priority": row["priority"], "status": row["status"], "created_at": row["created_at"],
                "idempotency_key": row["idempotency_key"]}

    def ping(self) -> None:
        self._conn().execute("SELECT 1").fetchone()

    def create(self, key: str, payload: object) -> CreateResult:
        key = validate_key(key)
        data = normalize(payload)
        digest = request_hash(data)
        conn = self._conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM tickets WHERE idempotency_key = ?", (key,)).fetchone()
            if row is not None:
                if row["request_hash"] != digest:
                    raise IdempotencyConflict(key)
                conn.execute("COMMIT")
                return CreateResult(self._public(row), True)
            created = self._clock().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            cur = conn.execute(
                "INSERT INTO tickets"
                " (reference, title, body, priority, created_at, idempotency_key, request_hash)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (data["reference"], data["title"], data["body"], data["priority"], created, key, digest),
            )
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (cur.lastrowid,)).fetchone()
            conn.execute("COMMIT")
            return CreateResult(self._public(row), False)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def get(self, ticket_id: int) -> dict[str, Any] | None:
        row = self._conn().execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return self._public(row) if row else None

    def find(self, reference: str | None, idempotency_key: str | None,
             limit: int = 100) -> list[dict[str, Any]]:
        clauses, args = [], []
        if reference is not None:
            clauses.append("reference = ?")
            args.append(reference)
        if idempotency_key is not None:
            clauses.append("idempotency_key = ?")
            args.append(idempotency_key)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn().execute(f"SELECT * FROM tickets{where} ORDER BY id LIMIT ?", (*args, limit))  # noqa: S608
        return [self._public(r) for r in rows]
