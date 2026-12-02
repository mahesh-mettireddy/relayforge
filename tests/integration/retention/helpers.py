"""Helpers for the retention integration tests. Synthetic data only."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from dbseed import h, ins, u

NOW = datetime.now(UTC)
CUTOFF = NOW - timedelta(days=30)  # the `before` bound of the jobs: OLD is purged, RECENT and seeded rows are kept
OLD = NOW - timedelta(days=400)
RECENT = NOW - timedelta(days=1)


def admin_exec(dsn: str, query: str, params: Any = None) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn) as c:
        cur = c.execute(query, params)  # type: ignore[arg-type]
        rows = cur.fetchall() if cur.description else []
        c.commit()
        return rows


def scalar(dsn: str, query: str, params: Any = None) -> Any:
    return admin_exec(dsn, query, params)[0][0]


def add_run(c: psycopg.Connection, t: Any, status: str) -> uuid.UUID:
    """A run seeded for tenant `t` (a seed_tenant result) in the given status."""
    rid = u()
    ins(c, "runs", tenant_id=t.tenant, id=rid, workflow_id=f"rf-run-{rid}", contract_revision_id=t.contract_rev,
        mode="live", status=status, goal="synthetic goal", submission_operation="POST /v1/runs",
        submission_key=f"{t.maker}:{rid}", request_hash=h(), requested_by=t.maker, command_seq_next=2,
        terminal_at=NOW if status in ("COMPLETED", "FAILED") else None)
    return rid


def add_run_events(c: psycopg.Connection, t: Any, run: uuid.UUID, times: list[datetime], start: int = 1) -> None:
    for i, when in enumerate(times):
        ins(c, "run_events", tenant_id=t.tenant, run_id=run, sequence=start + i, event_id=u(), type="run.progress",
            occurred_at=when, control_revision=1)


def add_artifact(c: psycopg.Connection, t: Any, *, expires_at: datetime | None, hold: bool = False,
                 kind: str = "REPORT", body: bytes = b"synthetic") -> uuid.UUID:
    aid = u()
    ins(c, "artifacts", tenant_id=t.tenant, id=aid, kind=kind, content_type="text/plain", byte_size=len(body),
        checksum_sha256=h(), sensitivity="INTERNAL", storage_ref=f"pg:{aid}", retention_class="ret:artifact",
        expires_at=expires_at, legal_hold=hold, state="ACTIVE", created_by=t.maker)
    ins(c, "artifact_blobs", tenant_id=t.tenant, artifact_id=aid, content=body)
    return aid


def bare_tenant(c: psycopg.Connection) -> uuid.UUID:
    """A tenant with no seeded rows, for tests that need an exact event range."""
    t = u()
    ins(c, "tenants", id=t, slug=f"bare-{t.hex[:10]}", display_name="Bare tenant", status="ACTIVE")
    return t
