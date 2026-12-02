"""Purge and erasure jobs run as rf_admin (DATA-RET-05, DATA-IMM-01, DATA-ART-05, A2-26).

The only way to DELETE from an immutable table is the retention gate of migration 0002: the session user is
rf_admin and the transaction-local setting `app.retention_job_id` names a RUNNING `retention_jobs` row of the
same tenant. rf_admin has BYPASSRLS, so every statement below carries an explicit `tenant_id` predicate.

Properties:
- Idempotent: a VERIFIED job is a no-op, deterministic audit IDs insert each audit row once, and the purge
  predicates only match rows that are still eligible.
- Resumable: the job is RUNNING and committed before the first delete. Each batch is its own transaction
that also
  adds its row count to `rows_affected`, so a crash loses at most the batch in flight and a rerun continues.
- Bounded: criteria carry an absolute `before` timestamp, so a retry purges the same range, never a wider one.
- Legal hold: rows with `legal_hold = true` are skipped and counted, never deleted.
- Audited: scheduled, started, completed and failed each write an audit row with counts only, no row content.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.retention.plan import (
    BATCH_SIZE,
    MAX_ATTEMPTS,
    TERMINAL_RUN_STATUSES,
    JobSpec,
    RetentionError,
    event_id_for,
    parse_before,
    validate_criteria,
)

log = logging.getLogger(__name__)

_MAX_BIGINT = 9223372036854775807

# Artifact rows a job may delete. Expiry jobs use the TTL, erasure takes every artifact except exports
# (an export outlives the erasure it was made for, until its own expiry).
_SQL_COUNT_ELIGIBLE = """SELECT count(*) FROM artifacts
    WHERE tenant_id = %(t)s AND state = 'ACTIVE' AND NOT legal_hold
      AND ((%(erasure)s AND kind <> 'EXPORT')
           OR (NOT %(erasure)s AND expires_at IS NOT NULL AND expires_at < %(b)s))"""
_SQL_COUNT_HELD = """SELECT count(*) FROM artifacts
    WHERE tenant_id = %(t)s AND state = 'ACTIVE' AND legal_hold
      AND ((%(erasure)s AND kind <> 'EXPORT')
           OR (NOT %(erasure)s AND expires_at IS NOT NULL AND expires_at < %(b)s))"""
_SQL_PICK_ARTIFACTS = """SELECT id, byte_size FROM artifacts
    WHERE tenant_id = %(t)s AND state = 'ACTIVE' AND NOT legal_hold
      AND ((%(erasure)s AND kind <> 'EXPORT')
           OR (NOT %(erasure)s AND expires_at IS NOT NULL AND expires_at < %(b)s))
    ORDER BY id LIMIT %(n)s FOR UPDATE SKIP LOCKED"""


@dataclass(frozen=True)
class JobOutcome:
    job_id: UUID
    state: str
    rows_affected: int
    skipped_legal_hold: int
    error_code: str | None = None


def _audit(
    conn: "psycopg.Connection[TupleRow]",
    tenant_id: UUID,
    job_id: UUID,
    name: str,
    attempt: int,
    reason_code: str | None,
    data: dict[str, Any],
) -> None:
    conn.execute(
        """INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, decision, reason_code, data)
           VALUES (%s, %s, %s, 'SYSTEM', 'N_A', %s, %s) ON CONFLICT (tenant_id, id) DO NOTHING""",
        (
            tenant_id,
            event_id_for(job_id, name, attempt),
            f"retention.job.{name}",
            reason_code,
            Jsonb({"job_id": str(job_id), **data}),
        ),
    )


def _lock_key(job_id: UUID) -> int:
    return job_id.int & 0x7FFFFFFFFFFFFFFF


class RetentionRunner:
    """Runs retention jobs with an rf_admin DSN. One connection per call, nothing is pooled or cached."""

    def __init__(self, admin_dsn: str, clock: Callable[[], datetime] | None = None) -> None:
        self._dsn = admin_dsn
        self._clock = clock or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------------ scheduling
    def schedule(self, spec: JobSpec) -> bool:
        """Insert the job as SCHEDULED. Returns False when a job with this ID already exists (idempotent)."""
        validate_criteria(spec.target_type, spec.retention_class, spec.criteria)
        with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, spec.tenant_id):
            row = conn.execute(
                """INSERT INTO retention_jobs (tenant_id, id, retention_class, target_type, criteria, state)
                   VALUES (%s, %s, %s, %s, %s, 'SCHEDULED') ON CONFLICT (tenant_id, id) DO NOTHING
                   RETURNING id""",
                (spec.tenant_id, spec.job_id, spec.retention_class, spec.target_type, Jsonb(spec.criteria)),
            ).fetchone()
            if row is not None:
                _audit(
                    conn,
                    spec.tenant_id,
                    spec.job_id,
                    "scheduled",
                    0,
                    None,
                    {"target_type": spec.target_type, "retention_class": spec.retention_class},
                )
            return row is not None

    def pending(self) -> list[tuple[UUID, UUID]]:
        """(tenant, job) pairs that still need work: scheduled, interrupted, or failed with attempts left."""
        with psycopg.connect(self._dsn) as conn:
            rows = conn.execute(
                """SELECT tenant_id, id FROM retention_jobs
                   WHERE state IN ('SCHEDULED','RUNNING') OR (state = 'FAILED' AND attempts < %s)
                   ORDER BY created_at, id""",
                (MAX_ATTEMPTS,),
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    # ------------------------------------------------------------------ running
    def run(self, tenant_id: UUID, job_id: UUID) -> JobOutcome:
        with psycopg.connect(self._dsn) as conn:
            # Session advisory lock: two runners never work on one job. Released when the connection closes.
            if not conn.execute("SELECT pg_try_advisory_lock(%s)", (_lock_key(job_id),)).fetchone()[0]:  # type: ignore[index]
                raise RetentionError("JOB_BUSY")
            conn.commit()
            job = self._claim(conn, tenant_id, job_id)
            if isinstance(job, JobOutcome):
                return job
            attempt, target_type, retention_class, criteria = job
            skipped = 0
            try:
                validate_criteria(target_type, retention_class, criteria)
                skipped = self._check_legal_hold(conn, tenant_id, job_id, target_type, criteria)
                while self._purge_batch(conn, tenant_id, job_id, target_type, criteria) > 0:
                    pass
                return self._verify(conn, tenant_id, job_id, attempt, target_type, criteria, skipped)
            except Exception as exc:
                conn.rollback()
                code = exc.code if isinstance(exc, RetentionError) else "RETENTION_UNEXPECTED"
                if not isinstance(exc, RetentionError):
                    log.exception(
                        "retention job %s failed", job_id
                    )  # exc text may contain row values: log type only
                return self._fail(conn, tenant_id, job_id, attempt, code, skipped)

    def _claim(self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, job_id: UUID) -> Any:
        with tenant_transaction(conn, tenant_id):
            row = conn.execute(
                """SELECT state, attempts, target_type, retention_class, criteria, COALESCE(rows_affected, 0)
                   FROM retention_jobs WHERE tenant_id = %s AND id = %s FOR UPDATE""",
                (tenant_id, job_id),
            ).fetchone()
            if row is None:
                raise RetentionError("JOB_NOT_FOUND")
            state, attempts, target_type, retention_class, criteria, rows = row
            if state == "VERIFIED":
                return JobOutcome(job_id, "VERIFIED", int(rows), 0)
            if attempts >= MAX_ATTEMPTS:
                raise RetentionError("MAX_ATTEMPTS_REACHED")
            attempt = attempts + 1
            conn.execute(
                """UPDATE retention_jobs SET state = 'RUNNING', attempts = %s, last_error_code = NULL,
                          revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s""",
                (attempt, tenant_id, job_id),
            )
            _audit(
                conn,
                tenant_id,
                job_id,
                "started",
                attempt,
                None,
                {"target_type": target_type, "attempt": attempt},
            )
        return attempt, target_type, retention_class, criteria

    def _fail(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        job_id: UUID,
        attempt: int,
        code: str,
        skipped: int,
    ) -> JobOutcome:
        with tenant_transaction(conn, tenant_id):
            rows = conn.execute(
                """UPDATE retention_jobs SET state = 'FAILED', last_error_code = %s, revision = revision + 1,
                          updated_at = now() WHERE tenant_id = %s AND id = %s RETURNING
                          COALESCE(rows_affected, 0)""",
                (code, tenant_id, job_id),
            ).fetchone()
            affected = int(rows[0]) if rows else 0
            _audit(conn, tenant_id, job_id, "failed", attempt, code, {"rows_affected": affected})
        return JobOutcome(job_id, "FAILED", affected, skipped, code)

    def _verify(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        job_id: UUID,
        attempt: int,
        target_type: str,
        criteria: dict[str, Any],
        skipped: int,
    ) -> JobOutcome:
        """Count what is still eligible. Zero remaining means VERIFIED (DATA-RET-05)."""
        with tenant_transaction(conn, tenant_id):
            remaining = self._count_eligible(conn, tenant_id, target_type, criteria)
            if remaining:
                raise RetentionError("RETENTION_VERIFY_REMAINING", str(remaining))
            row = conn.execute(
                """UPDATE retention_jobs SET state = 'VERIFIED', verified_at = now(), last_error_code = NULL,
                          revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s
                   RETURNING COALESCE(rows_affected, 0)""",
                (tenant_id, job_id),
            ).fetchone()
            affected = int(row[0]) if row else 0
            _audit(
                conn,
                tenant_id,
                job_id,
                "completed",
                attempt,
                None,
                {"rows_affected": affected, "skipped_legal_hold": skipped},
            )
        return JobOutcome(job_id, "VERIFIED", affected, skipped)

    # ------------------------------------------------------------------ legal hold
    def _check_legal_hold(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        job_id: UUID,
        target_type: str,
        criteria: dict[str, Any],
    ) -> int:
        """Record the hold check and return how many eligible rows are held back. Erasure also needs its
        gates."""
        with tenant_transaction(conn, tenant_id):
            if target_type == "artifacts_erasure":
                self._require_erasure_gates(conn, tenant_id, criteria)
            skipped = self._count_held(conn, tenant_id, target_type, criteria)
            conn.execute(
                "UPDATE retention_jobs SET legal_hold_checked_at = now() WHERE tenant_id = %s AND id = %s",
                (tenant_id, job_id),
            )
        return skipped

    @staticmethod
    def _require_erasure_gates(
        conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, criteria: dict[str, Any]
    ) -> None:
        status = conn.execute("SELECT status FROM tenants WHERE id = %s", (tenant_id,)).fetchone()
        if status is None or status[0] != "DELETING":
            raise RetentionError("TENANT_NOT_DELETING")
        ready = conn.execute(
            "SELECT 1 FROM audit_exports WHERE tenant_id = %s AND id = %s AND state = 'READY'",
            (tenant_id, UUID(str(criteria["export_id"]))),
        ).fetchone()
        if ready is None:
            raise RetentionError("EXPORT_NOT_READY")

    def _count_held(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        target_type: str,
        criteria: dict[str, Any],
    ) -> int:
        if target_type in ("artifacts", "artifacts_erasure"):
            row = conn.execute(
                _SQL_COUNT_HELD,
                self._artifact_params(tenant_id, target_type, criteria),
            ).fetchone()
            return int(row[0]) if row else 0
        if target_type == "audit_events":
            return (
                self._audit_count(conn, tenant_id, criteria) if self._tenant_has_hold(conn, tenant_id) else 0
            )
        return 0

    @staticmethod
    def _tenant_has_hold(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID) -> bool:
        """Audit rows carry no hold flag. While any artifact or entity revision of the tenant is held, the
        tenant's audit rows are kept (conservative reading of DATA-RET-04)."""
        row = conn.execute(
            """SELECT EXISTS (SELECT 1 FROM artifacts WHERE tenant_id = %(t)s AND legal_hold)
                   OR EXISTS (SELECT 1 FROM entity_revisions WHERE tenant_id = %(t)s AND legal_hold)""",
            {"t": tenant_id},
        ).fetchone()
        return bool(row and row[0])

    @staticmethod
    def _audit_count(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, criteria: dict[str, Any]) -> int:
        row = conn.execute(
            "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND occurred_at < %s",
            (tenant_id, parse_before(criteria)),
        ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------ eligibility
    @staticmethod
    def _artifact_params(tenant_id: UUID, target_type: str, criteria: dict[str, Any]) -> dict[str, Any]:
        erasure = target_type == "artifacts_erasure"
        return {
            "t": tenant_id,
            "erasure": erasure,
            "b": None if erasure else parse_before(criteria),
            "n": BATCH_SIZE,
        }

    def _count_eligible(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        target_type: str,
        criteria: dict[str, Any],
    ) -> int:
        if target_type in ("artifacts", "artifacts_erasure"):
            row = conn.execute(
                _SQL_COUNT_ELIGIBLE,
                self._artifact_params(tenant_id, target_type, criteria),
            ).fetchone()
        elif target_type == "audit_events":
            if self._tenant_has_hold(conn, tenant_id):
                return 0
            row = conn.execute(
                "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND occurred_at < %s",
                (tenant_id, parse_before(criteria)),
            ).fetchone()
        elif target_type == "run_events":
            row = conn.execute(
                """SELECT count(*) FROM run_events e JOIN runs r ON r.tenant_id = e.tenant_id AND r.id =
                e.run_id
                   WHERE e.tenant_id = %s AND e.occurred_at < %s AND r.status = ANY(%s)""",
                (tenant_id, parse_before(criteria), list(TERMINAL_RUN_STATUSES)),
            ).fetchone()
        else:  # tenant_events
            row = conn.execute(
                "SELECT count(*) FROM tenant_events WHERE tenant_id = %s AND occurred_at < %s",
                (tenant_id, parse_before(criteria)),
            ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------ one batch
    def _purge_batch(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        job_id: UUID,
        target_type: str,
        criteria: dict[str, Any],
    ) -> int:
        """Delete up to BATCH_SIZE rows in one transaction, with the retention gate open. Returns rows
        deleted."""
        with tenant_transaction(conn, tenant_id):
            conn.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(job_id),))
            if target_type == "run_events":
                n = self._purge_run_events(conn, tenant_id, parse_before(criteria))
            elif target_type == "tenant_events":
                n = self._purge_tenant_events(conn, tenant_id, parse_before(criteria))
            elif target_type == "audit_events":
                n = self._purge_audit(conn, tenant_id, parse_before(criteria))
            else:
                n = self._purge_artifacts(conn, tenant_id, target_type, criteria)
            if n:
                conn.execute(
                    """UPDATE retention_jobs SET rows_affected = COALESCE(rows_affected, 0) + %s,
                    updated_at = now()
                       WHERE tenant_id = %s AND id = %s""",
                    (n, tenant_id, job_id),
                )
            return n

    @staticmethod
    def _purge_run_events(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, before: datetime) -> int:
        # Only a leading range of a terminal run is purged, so event_retention_floor stays an exact boundary.
        rows = conn.execute(
            """WITH victims AS (
                 SELECT e.run_id, e.sequence FROM run_events e
                 JOIN runs r ON r.tenant_id = e.tenant_id AND r.id = e.run_id
                 WHERE e.tenant_id = %(t)s AND e.occurred_at < %(b)s AND r.status = ANY(%(term)s)
                   AND e.sequence < COALESCE((SELECT min(x.sequence) FROM run_events x
                         WHERE x.tenant_id = e.tenant_id AND x.run_id = e.run_id AND x.occurred_at >=
                         %(b)s), %(big)s)
                 ORDER BY e.run_id, e.sequence LIMIT %(n)s FOR UPDATE OF e SKIP LOCKED),
               d AS (DELETE FROM run_events e USING victims v
                     WHERE e.tenant_id = %(t)s AND e.run_id = v.run_id AND e.sequence = v.sequence
                     RETURNING e.run_id, e.sequence)
               SELECT run_id, max(sequence), count(*) FROM d GROUP BY run_id""",
            {
                "t": tenant_id,
                "b": before,
                "term": list(TERMINAL_RUN_STATUSES),
                "n": BATCH_SIZE,
                "big": _MAX_BIGINT,
            },
        ).fetchall()
        for run_id, top, _count in rows:
            conn.execute(
                """UPDATE runs SET event_retention_floor = GREATEST(event_retention_floor, %s)
                   WHERE tenant_id = %s AND id = %s""",
                (top, tenant_id, run_id),
            )
        return sum(int(r[2]) for r in rows)

    @staticmethod
    def _purge_tenant_events(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, before: datetime) -> int:
        row = conn.execute(
            """WITH victims AS (
                 SELECT e.sequence FROM tenant_events e
                 WHERE e.tenant_id = %(t)s AND e.occurred_at < %(b)s
                   AND e.sequence < COALESCE((SELECT min(x.sequence) FROM tenant_events x
                         WHERE x.tenant_id = e.tenant_id AND x.occurred_at >= %(b)s), %(big)s)
                 ORDER BY e.sequence LIMIT %(n)s FOR UPDATE OF e SKIP LOCKED),
               d AS (DELETE FROM tenant_events e USING victims v
                     WHERE e.tenant_id = %(t)s AND e.sequence = v.sequence RETURNING e.sequence)
               SELECT max(sequence), count(*) FROM d""",
            {"t": tenant_id, "b": before, "n": BATCH_SIZE, "big": _MAX_BIGINT},
        ).fetchone()
        if row is None or not row[1]:
            return 0
        conn.execute(
            "UPDATE tenants SET event_retention_floor = GREATEST(event_retention_floor, %s) WHERE id = %s",
            (row[0], tenant_id),
        )
        return int(row[1])

    def _purge_audit(self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, before: datetime) -> int:
        if self._tenant_has_hold(conn, tenant_id):
            return 0
        row = conn.execute(
            """WITH victims AS (
                 SELECT id FROM audit_events WHERE tenant_id = %(t)s AND occurred_at < %(b)s
                 ORDER BY occurred_at, id LIMIT %(n)s FOR UPDATE SKIP LOCKED),
               d AS (DELETE FROM audit_events e USING victims v WHERE e.tenant_id = %(t)s AND e.id = v.id
               RETURNING 1)
               SELECT count(*) FROM d""",
            {"t": tenant_id, "b": before, "n": BATCH_SIZE},
        ).fetchone()
        return int(row[0]) if row else 0

    def _purge_artifacts(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        target_type: str,
        criteria: dict[str, Any],
    ) -> int:
        """DATA-ART-05: delete the blob row, keep the metadata row as DELETED, release storage usage."""
        picked = conn.execute(
            _SQL_PICK_ARTIFACTS,
            self._artifact_params(tenant_id, target_type, criteria),
        ).fetchall()
        if not picked:
            return 0
        ids = [r[0] for r in picked]
        conn.execute(
            "DELETE FROM artifact_blobs WHERE tenant_id = %s AND artifact_id = ANY(%s)", (tenant_id, ids)
        )
        conn.execute(
            "UPDATE artifacts SET state = 'DELETED', deleted_at = now() "
            "WHERE tenant_id = %s AND id = ANY(%s)",
            (tenant_id, ids),
        )
        conn.execute(
            """UPDATE tenant_storage_usage SET bytes_used = GREATEST(bytes_used - %s, 0),
                      artifact_count = GREATEST(artifact_count - %s, 0), updated_at = now() WHERE
                      tenant_id = %s""",
            (sum(int(r[1]) for r in picked), len(ids), tenant_id),
        )
        return len(ids)
