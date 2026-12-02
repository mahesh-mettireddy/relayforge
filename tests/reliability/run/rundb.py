"""Row builders and readers for the run suite. Written as rf_admin (BYPASSRLS). Synthetic data only."""
import os
import uuid
from types import SimpleNamespace
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

BUDGET_KINDS = ("TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES")
DEFAULT_LIMITS = {k: 1000 for k in BUDGET_KINDS} | {"WALL_TIME_MS": 3_600_000}


def make_run(admin: "psycopg.Connection", t: SimpleNamespace, status: str = "QUEUED", *,
             limits: dict[str, int] | None = None, mode: str = "shadow", **extra: Any) -> uuid.UUID:
    run = uuid.uuid4()
    cols: dict[str, Any] = {
        "tenant_id": t.tenant, "id": run, "workflow_id": f"rf-run-{t.tenant}-{run}",
        "contract_revision_id": t.contract_rev, "mode": mode, "status": status, "goal": "synthetic goal",
        "submission_operation": "POST /v1/runs", "submission_key": f"{t.maker}:{run}",
        "request_hash": os.urandom(32), "requested_by": t.maker, "command_seq_next": 1,
    }
    cols.update(extra)
    names = list(cols)
    admin.execute(f"INSERT INTO runs ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(cols))})", list(cols.values()))
    for kind, limit in {**DEFAULT_LIMITS, **(limits or {})}.items():
        admin.execute(
            "INSERT INTO run_budgets (tenant_id, run_id, kind, limit_value, currency, ceiling) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (t.tenant, run, kind, limit, "USD" if kind == "COST" else None, limit * 2),
        )
    return run


def workflow_id(t: SimpleNamespace, run: uuid.UUID) -> str:
    return f"rf-run-{t.tenant}-{run}"


def start_arg(t: SimpleNamespace, run: uuid.UUID) -> dict[str, str]:
    return {"tenant_id": str(t.tenant), "run_id": str(run)}


def add_plan(admin: "psycopg.Connection", t: SimpleNamespace, run: uuid.UUID, kinds: list[str]) -> list[uuid.UUID]:
    """A plan revision 1 with PENDING steps of the given kinds (what the proposal path will write later)."""
    admin.execute(
        "INSERT INTO plan_revisions (tenant_id, id, run_id, revision_no, goal_revision, plan, plan_hash, created_by_kind) "
        "VALUES (%s, %s, %s, 1, 1, %s, %s, 'PLANNER')",
        (t.tenant, uuid.uuid4(), run, Jsonb({"steps": kinds}), os.urandom(32)),
    )
    admin.execute("UPDATE runs SET current_plan_revision = 1 WHERE tenant_id = %s AND id = %s", (t.tenant, run))
    ids = []
    for no, kind in enumerate(kinds, start=1):
        sid = uuid.uuid4()
        admin.execute(
            "INSERT INTO steps (tenant_id, id, run_id, plan_revision_no, step_no, kind, state) "
            "VALUES (%s, %s, %s, 1, %s, %s, 'PENDING')", (t.tenant, sid, run, no, kind),
        )
        ids.append(sid)
    return ids


def add_command(admin: "psycopg.Connection", t: SimpleNamespace, run: uuid.UUID, ctype: str, *,
                expected_revision: int | None = None, payload: dict[str, Any] | None = None,
                seq: int | None = None) -> uuid.UUID:
    """Persist a command the way the API does: next sequence from the run row, state PERSISTED."""
    if seq is None:
        seq = admin.execute(
            "UPDATE runs SET command_seq_next = command_seq_next + 1 WHERE tenant_id = %s AND id = %s "
            "RETURNING command_seq_next - 1", (t.tenant, run)).fetchone()[0]  # type: ignore[index]
    cid = uuid.uuid4()
    admin.execute(
        "INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, "
        "expected_control_revision, payload, request_hash, requested_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'PERSISTED', %s, %s, %s, %s)",
        (t.tenant, uuid.uuid4(), run, cid, seq, ctype, expected_revision, Jsonb(payload or {}),
         os.urandom(32), t.maker),
    )
    return cid


def add_action(admin: "psycopg.Connection", t: SimpleNamespace, run: uuid.UUID, step: uuid.UUID,
               status: str) -> uuid.UUID:
    """An action row in the given status. Used to put an effect in flight or unknown for the safe-boundary tests."""
    aid = uuid.uuid4()
    admin.execute(
        "INSERT INTO action_proposals (tenant_id, id, run_id, plan_revision_no, step_id, proposal_id, capability_id, "
        "effect_class, status, resolution_basis, arguments, arguments_classification, canonical_hash, hash_version, resource_key, "
        "desired_outcome, justification, risk_class, dependency_vector_hash, idempotency_key) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s, 'WRITE', %s, %s, '{}', 'INTERNAL', %s, 1, %s, 'o', 'j', 'LOW', %s, %s)",
        (t.tenant, aid, run, step, uuid.uuid4(), t.write_cap, status,
         "VERIFIED" if status.startswith("VERIFIED") else None, os.urandom(32), f"res-{aid}",
         os.urandom(32), f"idem-{aid}"),
    )
    return aid


def set_action_status(admin: "psycopg.Connection", action: uuid.UUID, status: str) -> None:
    admin.execute("UPDATE action_proposals SET status = %s, resolution_basis = 'VERIFIED' WHERE id = %s", (status, action))


def run_row(admin: "psycopg.Connection", run: uuid.UUID) -> dict[str, Any]:
    cur = admin.execute(
        "SELECT status, status_reason, control_revision, pause_requested, cancel_requested_at IS NOT NULL AS cancel, "
        "applied_command_seq, last_event_sequence, terminal_at IS NOT NULL AS terminal, current_plan_revision "
        "FROM runs WHERE id = %s", (run,))
    names = [d.name for d in cur.description or []]
    return dict(zip(names, cur.fetchone() or (), strict=True))


def command_row(admin: "psycopg.Connection", cid: uuid.UUID) -> tuple[str, str | None]:
    row = admin.execute("SELECT state, reject_reason_code FROM commands WHERE command_id = %s", (cid,)).fetchone()
    return (row[0], row[1]) if row else ("MISSING", None)


def budget(admin: "psycopg.Connection", run: uuid.UUID, kind: str) -> dict[str, Any]:
    row = admin.execute(
        "SELECT limit_value, reserved, consumed, unknown_usage_charged FROM run_budgets WHERE run_id = %s AND kind = %s",
        (run, kind)).fetchone()
    assert row is not None
    return {"limit": row[0], "reserved": row[1], "consumed": row[2], "unknown": row[3]}


def step_states(admin: "psycopg.Connection", run: uuid.UUID) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in admin.execute(
        "SELECT kind, state FROM steps WHERE run_id = %s ORDER BY step_no", (run,)).fetchall()]


def event_types(admin: "psycopg.Connection", run: uuid.UUID) -> list[str]:
    return [r[0] for r in admin.execute(
        "SELECT type FROM run_events WHERE run_id = %s ORDER BY sequence", (run,)).fetchall()]
