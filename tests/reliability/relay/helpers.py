"""Row builders for the T15 suite. Written as rf_admin (BYPASSRLS). Synthetic data only."""
import os
import uuid
from types import SimpleNamespace
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

TERMINAL = ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")


def make_run(admin: "psycopg.Connection", t: SimpleNamespace, status: str = "QUEUED", **extra: Any) -> uuid.UUID:
    run = uuid.uuid4()
    cols: dict[str, Any] = {
        "tenant_id": t.tenant, "id": run, "workflow_id": f"rf-run-{t.tenant}-{run}",
        "contract_revision_id": t.contract_rev, "mode": "live", "status": status, "goal": "synthetic goal",
        "submission_operation": "POST /v1/runs", "submission_key": f"{t.maker}:{run}",
        "request_hash": os.urandom(32), "requested_by": t.maker, "command_seq_next": 10,
    }
    if status in TERMINAL:
        cols["terminal_at"] = "now()"
    cols.update(extra)
    names = list(cols)
    values = ["now()" if v == "now()" else "%s" for v in cols.values()]
    params = [v for v in cols.values() if v != "now()"]
    admin.execute(f"INSERT INTO runs ({', '.join(names)}) VALUES ({', '.join(values)})", params)  # noqa: S608
    return run


def run_workflow_id(t: SimpleNamespace, run: uuid.UUID) -> str:
    return f"rf-run-{t.tenant}-{run}"


def add_command(admin: "psycopg.Connection", t: SimpleNamespace, run: uuid.UUID, seq: int,
                state: str = "PERSISTED") -> tuple[uuid.UUID, uuid.UUID]:
    cid, row = uuid.uuid4(), uuid.uuid4()
    admin.execute(
        "INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, request_hash, "
        "requested_by, delivered_at) VALUES (%s, %s, %s, %s, %s, 'PAUSE', %s, %s, %s, "
        "CASE WHEN %s = 'DELIVERED' THEN now() - interval '1 hour' END)",
        (t.tenant, row, run, cid, seq, state, os.urandom(32), t.maker, state),
    )
    return row, cid


def add_outbox(admin: "psycopg.Connection", t: SimpleNamespace, run: uuid.UUID, kind: str,
               command_id: uuid.UUID | None = None, workflow_id: str | None = None,
               payload: dict[str, Any] | None = None) -> uuid.UUID:
    oid = uuid.uuid4()
    admin.execute(
        "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, command_id, state, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'PENDING', %s)",
        (t.tenant, oid, run, kind, workflow_id or run_workflow_id(t, run), command_id, Jsonb(payload or {"watermark": 1})),
    )
    return oid


def outbox_row(admin: "psycopg.Connection", oid: uuid.UUID) -> dict[str, Any]:
    cur = admin.execute(
        "SELECT state, attempt, claim_generation, delivery_note, last_error_code, lease_owner, "
        "next_attempt_at > now() AS backed_off FROM outbox WHERE id = %s", (oid,))
    names = [d.name for d in cur.description or []]
    return dict(zip(names, cur.fetchone() or (), strict=True))


def expire_lease(admin: "psycopg.Connection", oid: uuid.UUID) -> None:
    admin.execute("UPDATE outbox SET lease_expires_at = now() - interval '1 second' WHERE id = %s", (oid,))


def command_state(admin: "psycopg.Connection", row: uuid.UUID) -> str:
    return str(admin.execute("SELECT state FROM commands WHERE id = %s", (row,)).fetchone()[0])  # type: ignore[index]


def queue(admin: "psycopg.Connection", t: SimpleNamespace, subject_type: str, subject: uuid.UUID,
          run: uuid.UUID | None = None) -> uuid.UUID:
    qid = uuid.uuid4()
    admin.execute(
        "INSERT INTO reconcile_queue (tenant_id, id, subject_type, subject_id, run_id, due_at) "
        "VALUES (%s, %s, %s, %s, %s, now() - interval '1 second')",
        (t.tenant, qid, subject_type, subject, run),
    )
    return qid
