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
    ERASURE_SCRUBBED,
    ERASURE_STEPS,
    MAX_ATTEMPTS,
    SCRUB_MARKER,
    TERMINAL_RUN_STATUSES,
    JobSpec,
    RetentionError,
    erasure_scope,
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


# Operational and ephemeral tables a scheduled job purges (DATA-RET-01): table, eligibility predicate.
# The predicates are constants of this module and never contain input. Rows are picked by physical
# address, so no key is assumed.
_SIMPLE_PREDICATES = {
    "outbox": "state = 'DELIVERED' AND delivered_at < %(b)s",
    "idempotency_keys": "expires_at < %(b)s",
    "sessions": "(expires_at < %(b)s OR revoked_at < %(b)s)",
}
_ERASE_ALL = "TRUE"
_FAR_FUTURE = datetime(9999, 12, 31, tzinfo=UTC)


@dataclass(frozen=True)
class JobOutcome:
    """`state` PARTIAL (erasure only) means: the database scope in `scope["purged"]` is verified empty, and
    what `scope["retained"]` and `scope["external_not_covered"]` name was not erased. Never VERIFIED."""

    job_id: UUID
    state: str
    rows_affected: int
    skipped_legal_hold: int
    error_code: str | None = None
    scope: dict[str, Any] | None = None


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
            if state in ("VERIFIED", "PARTIAL"):
                return JobOutcome(
                    job_id, state, int(rows), 0, None, erasure_scope() if state == "PARTIAL" else None
                )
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
        """Count what is still eligible. Zero remaining means VERIFIED (DATA-RET-05). Erasure never reaches
        VERIFIED: it ends PARTIAL, because retained tables and external stores stay outside a count."""
        erasure = target_type == "tenant_erasure"
        with tenant_transaction(conn, tenant_id):
            remaining = self._count_eligible(conn, tenant_id, target_type, criteria)
            if remaining:
                raise RetentionError("RETENTION_VERIFY_REMAINING", str(remaining))
            final = "PARTIAL" if erasure else "VERIFIED"
            row = conn.execute(
                """UPDATE retention_jobs SET state = %s, verified_at = CASE WHEN %s THEN NULL ELSE now() END,
                          last_error_code = NULL, revision = revision + 1, updated_at = now()
                   WHERE tenant_id = %s AND id = %s RETURNING COALESCE(rows_affected, 0)""",
                (final, erasure, tenant_id, job_id),
            ).fetchone()
            affected = int(row[0]) if row else 0
            scope = erasure_scope() if erasure else None
            _audit(
                conn,
                tenant_id,
                job_id,
                "completed",
                attempt,
                "ERASURE_PARTIAL" if erasure else None,
                {"rows_affected": affected, "skipped_legal_hold": skipped, "state": final, **(scope or {})},
            )
        return JobOutcome(job_id, final, affected, skipped, None, scope)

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
            if target_type == "tenant_erasure":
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
        if target_type in ("artifacts", "tenant_erasure"):
            row = conn.execute(
                _SQL_COUNT_HELD,
                self._artifact_params(tenant_id, target_type, criteria),
            ).fetchone()
            held = int(row[0]) if row else 0
            if target_type == "tenant_erasure":  # a held entity revision keeps its entity
                held += int(
                    conn.execute(
                        "SELECT count(*) FROM entity_revisions WHERE tenant_id = %s AND legal_hold",
                        (tenant_id,),
                    ).fetchone()[0]  # type: ignore[index]
                )
            return held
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
        erasure = target_type == "tenant_erasure"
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
        if target_type == "tenant_erasure":
            return self._count_erasure(conn, tenant_id, criteria)
        if target_type in _SIMPLE_PREDICATES:
            predicate = _SIMPLE_PREDICATES[target_type]
            row = conn.execute(
                f"SELECT count(*) FROM {target_type} WHERE tenant_id = %(t)s AND {predicate}",  # noqa: S608
                {"t": tenant_id, "b": parse_before(criteria)},
            ).fetchone()
        elif target_type == "artifacts":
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
            elif target_type in _SIMPLE_PREDICATES:
                n = self._purge_simple(
                    conn, tenant_id, target_type, _SIMPLE_PREDICATES[target_type], parse_before(criteria)
                )
            elif target_type == "tenant_erasure":
                n = self._erase_batch(conn, tenant_id, criteria)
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
    def _purge_simple(
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        table: str,
        predicate: str,
        before: datetime | None,
    ) -> int:
        """Delete up to BATCH_SIZE rows of one operational table, picked by physical address."""
        row = conn.execute(
            f"""WITH victims AS (SELECT ctid AS addr FROM {table} WHERE tenant_id = %(t)s AND {predicate}
                                  LIMIT %(n)s FOR UPDATE SKIP LOCKED),
                  d AS (DELETE FROM {table} x USING victims v WHERE x.ctid = v.addr AND x.tenant_id = %(t)s
                        RETURNING 1)
                SELECT count(*) FROM d""",  # noqa: S608
            {"t": tenant_id, "b": before, "n": BATCH_SIZE},
        ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------ erasure (RET-05, RET-14)
    def begin_erasure(self, tenant_id: UUID, export_id: UUID) -> bool:
        """Move the tenant to DELETING with an audit row (RET-14). Needs a READY export of the same tenant.

        Returns False when the tenant already was DELETING (repeat call). A tenant in any other state than
        ACTIVE or SUSPENDED raises. The audit row has a deterministic ID, so a repeat writes it once."""
        with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tenant_id):
            row = conn.execute("SELECT status FROM tenants WHERE id = %s FOR UPDATE", (tenant_id,)).fetchone()
            if row is None:
                raise RetentionError("TENANT_NOT_FOUND")
            ready = conn.execute(
                "SELECT 1 FROM audit_exports WHERE tenant_id = %s AND id = %s AND state = 'READY'",
                (tenant_id, export_id),
            ).fetchone()
            if ready is None:
                raise RetentionError("EXPORT_NOT_READY")
            if row[0] == "DELETING":
                return False
            if row[0] not in ("ACTIVE", "SUSPENDED"):
                raise RetentionError("TENANT_STATE_INVALID", str(row[0]))
            conn.execute(
                "UPDATE tenants SET status = 'DELETING', revision = revision + 1, updated_at = now() "
                "WHERE id = %s",
                (tenant_id,),
            )
            conn.execute(
                """INSERT INTO audit_events
                     (tenant_id, id, event_type, actor_kind, decision, reason_code, data)
                   VALUES (%s, %s, 'tenant.deleting', 'SYSTEM', 'N_A', 'ERASURE_REQUESTED', %s)
                   ON CONFLICT (tenant_id, id) DO NOTHING""",
                (
                    tenant_id,
                    event_id_for(tenant_id, "tenant-deleting", 0),
                    Jsonb({"export_id": str(export_id), "from": row[0]}),
                ),
            )
        return True

    def _erase_batch(
        self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, criteria: dict[str, Any]
    ) -> int:
        """One batch of the first ERASURE_STEPS table that still has rows. Children come before parents."""
        for step, tables in ERASURE_STEPS:
            for table in tables:
                n = self._erase_table(conn, tenant_id, step, table, criteria)
                if n:
                    return n
        return self._scrub_recovery_reasons(conn, tenant_id)

    @staticmethod
    def _scrub_recovery_reasons(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID) -> int:
        """Minimise the free text of the tenant's recovery records (RET-06, DATA-RET-04).

        The rows stay, so the audit history remains countable and append-only, and a RECONCILE_ONLY
        tenant stays blocked. Events go first, so the REVISE event that the row update writes already
        carries the marker. The platform row and its events have no tenant and are never matched. Rows
        already carrying the marker are not counted again.
        """
        total = 0
        for table in ("recovery_mode_events", "recovery_mode"):
            column = ERASURE_SCRUBBED[table]
            total += conn.execute(
                f"UPDATE {table} SET {column} = %(m)s WHERE tenant_id = %(t)s "  # noqa: S608 constants of this module
                f"AND {column} IS NOT NULL AND {column} <> %(m)s",
                {"t": tenant_id, "m": SCRUB_MARKER},
            ).rowcount
        return total

    def _erase_table(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        step: str,
        table: str,
        criteria: dict[str, Any],
    ) -> int:
        if table == "artifact_blobs":
            return self._purge_artifacts(conn, tenant_id, "tenant_erasure", criteria)
        if table == "run_events":
            return self._erase_run_events(conn, tenant_id)
        if table == "tenant_events":
            return self._purge_tenant_events(conn, tenant_id, _FAR_FUTURE)
        if table == "entity_revisions":
            return self._erase_entities(conn, tenant_id)
        if table == "entities":
            return 0  # deleted with its revisions in the same statement
        return self._purge_simple(conn, tenant_id, table, _ERASE_ALL, None)

    @staticmethod
    def _erase_run_events(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID) -> int:
        rows = conn.execute(
            """WITH victims AS (SELECT ctid AS addr FROM run_events WHERE tenant_id = %(t)s
                                 LIMIT %(n)s FOR UPDATE SKIP LOCKED),
                    d AS (DELETE FROM run_events e USING victims v
                          WHERE e.ctid = v.addr AND e.tenant_id = %(t)s
                          RETURNING e.run_id, e.sequence)
               SELECT run_id, max(sequence), count(*) FROM d GROUP BY run_id""",
            {"t": tenant_id, "n": BATCH_SIZE},
        ).fetchall()
        for run_id, top, _count in rows:
            conn.execute(
                """UPDATE runs SET event_retention_floor = GREATEST(event_retention_floor, %s)
                   WHERE tenant_id = %s AND id = %s""",
                (top, tenant_id, run_id),
            )
        return sum(int(r[2]) for r in rows)

    @staticmethod
    def _erase_entities(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID) -> int:
        """An entity and all its revisions go together (they reference each other, so one statement),
        unless one revision is under legal hold. Then the entity stays complete and is counted as held."""
        row = conn.execute(
            """WITH victims AS (
                 SELECT e.id FROM entities e
                 WHERE e.tenant_id = %(t)s AND NOT EXISTS (
                         SELECT 1 FROM entity_revisions r
                         WHERE r.tenant_id = e.tenant_id AND r.entity_id = e.id AND r.legal_hold)
                 ORDER BY e.id LIMIT %(n)s FOR UPDATE SKIP LOCKED),
               r AS (DELETE FROM entity_revisions x USING victims v
                     WHERE x.tenant_id = %(t)s AND x.entity_id = v.id RETURNING 1),
               d AS (DELETE FROM entities x USING victims v
                     WHERE x.tenant_id = %(t)s AND x.id = v.id RETURNING 1)
               SELECT (SELECT count(*) FROM r) + (SELECT count(*) FROM d)""",
            {"t": tenant_id, "n": BATCH_SIZE},
        ).fetchone()
        return int(row[0]) if row else 0

    def _count_erasure(
        self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, criteria: dict[str, Any]
    ) -> int:
        """Rows an erasure still has to remove: everything in ERASURE_STEPS except legal-hold rows."""
        total = 0
        for _step, tables in ERASURE_STEPS:
            for table in tables:
                if table == "artifact_blobs":
                    row = conn.execute(
                        _SQL_COUNT_ELIGIBLE, self._artifact_params(tenant_id, "tenant_erasure", criteria)
                    ).fetchone()
                elif table == "entity_revisions":
                    row = conn.execute(
                        """SELECT count(*) FROM entity_revisions r WHERE r.tenant_id = %(t)s AND NOT EXISTS (
                             SELECT 1 FROM entity_revisions h WHERE h.tenant_id = r.tenant_id
                               AND h.entity_id = r.entity_id AND h.legal_hold)""",
                        {"t": tenant_id},
                    ).fetchone()
                elif table == "entities":
                    row = conn.execute(
                        """SELECT count(*) FROM entities e WHERE e.tenant_id = %(t)s AND NOT EXISTS (
                             SELECT 1 FROM entity_revisions h
                             WHERE h.tenant_id = e.tenant_id AND h.entity_id = e.id AND h.legal_hold)""",
                        {"t": tenant_id},
                    ).fetchone()
                else:
                    query = f"SELECT count(*) FROM {table} WHERE tenant_id = %s"  # noqa: S608
                    row = conn.execute(query, (tenant_id,)).fetchone()
                total += int(row[0]) if row else 0
        for table, column in ERASURE_SCRUBBED.items():
            query = (
                f"SELECT count(*) FROM {table} WHERE tenant_id = %s AND {column} IS NOT NULL "  # noqa: S608
                f"AND {column} <> %s"
            )
            row = conn.execute(query, (tenant_id, SCRUB_MARKER)).fetchone()
            total += int(row[0]) if row else 0
        return total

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
