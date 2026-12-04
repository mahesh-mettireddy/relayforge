"""PostgreSQL stores of the evaluation service (TASK-28). One class per database role, so a role can only
do what
the grant matrix gives it (DATA-ROL-01..05, EVAL-06):

  * `PgEvalAdmin` (rf_api): registers immutable dataset versions and declares runs.
  * `PgRunLifecycle` (rf_worker): QUEUED to RUNNING to a final state. It cannot read holdout cases.
  * `PgGradingStore` (rf_grader): reads every case including holdout and writes `eval_results` and the
  summary.

All stores are synchronous and run each call in one explicit tenant transaction (A2-33).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from relayforge.application.evaluation.dataset import DatasetBundle
from relayforge.application.evaluation.declaration import (
    ThresholdDeclarationError,
    dataset_created_at,
    parse,
    require_current,
)
from relayforge.application.evaluation.grading import grader_hash
from relayforge.application.evaluation.model import (
    CaseGrade,
    CaseSpec,
    OutcomeClass,
)
from relayforge.application.evaluation.ports import (
    RunHeader,
    StoredCase,
    StoredDataset,
    StoredResult,
)
from relayforge.application.evaluation.service import config_hash_of, declared_environment
from relayforge.application.evaluation.verdict import ThresholdError, validate_thresholds
from relayforge.domain.errors import NotFound, RevisionConflict, StateConflict
from relayforge.domain.ids import TenantContext
from relayforge.infrastructure.db.tenant_context import tenant_transaction

Connect = Callable[[], AbstractContextManager["psycopg.Connection[Any]"]]
INPUT_RETENTION = "ret:artifact"


class PgEvalAdmin:
    """rf_api."""

    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def register_dataset(self, ctx: TenantContext, bundle: DatasetBundle, created_by: UUID) -> UUID:
        """Insert an immutable dataset version. The same name and version again is a conflict, never
        an update."""
        dataset_id = uuid4()
        usage_bytes = 0
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            conn.execute(
                "INSERT INTO eval_datasets (tenant_id, id, name, version_no, content_hash, designation, "
                "provenance, "
                "data_handling, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    ctx.tenant_id,
                    dataset_id,
                    bundle.name,
                    bundle.version_no,
                    bundle.content_hash,
                    bundle.designation,
                    Jsonb(dict(bundle.provenance)),
                    bundle.data_handling,
                    created_by,
                ),
            )
            for case in bundle.cases:
                usage_bytes += self._insert_case(conn, ctx, dataset_id, case, created_by)
            conn.execute(
                "INSERT INTO tenant_storage_usage (tenant_id, bytes_used, artifact_count) VALUES (%s, "
                "%s, %s) "
                "ON CONFLICT (tenant_id) DO UPDATE SET bytes_used = tenant_storage_usage.bytes_used + "
                "EXCLUDED.bytes_used, "
                "artifact_count = tenant_storage_usage.artifact_count + EXCLUDED.artifact_count, "
                "updated_at = now()",
                (ctx.tenant_id, usage_bytes, len(bundle.cases)),
            )
        return dataset_id

    @staticmethod
    def _insert_case(
        conn: psycopg.Connection[Any], ctx: TenantContext, dataset_id: UUID, case: CaseSpec, created_by: UUID
    ) -> int:
        # The artifact holds a pointer only. The snapshot lives in `eval_cases.assertions`, where the holdout
        # policy hides it from rf_api and rf_worker, so no holdout input is readable through `artifacts`.
        snapshot_sha = hashlib.sha256(json.dumps(case.snapshot, sort_keys=True).encode()).hexdigest()
        body = json.dumps(
            {"case_key": case.case_key, "snapshot_sha256": snapshot_sha}, sort_keys=True
        ).encode()
        artifact_id = uuid4()
        conn.execute(
            "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, "
            "sensitivity, "
            "storage_ref, retention_class, state, created_by) VALUES (%s, %s, 'INPUT_FILE', "
            "'application/json', %s, "
            "%s, 'INTERNAL', %s, %s, 'ACTIVE', %s)",
            (
                ctx.tenant_id,
                artifact_id,
                len(body),
                hashlib.sha256(body).digest(),
                f"pg:{artifact_id}",
                INPUT_RETENTION,
                created_by,
            ),
        )
        conn.execute(
            "INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s)",
            (ctx.tenant_id, artifact_id, body),
        )
        conn.execute(
            "INSERT INTO eval_cases (tenant_id, id, dataset_id, case_key, split, adversarial, input_ref, "
            "expected, "
            "assertions) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                ctx.tenant_id,
                uuid4(),
                dataset_id,
                case.case_key,
                case.split,
                case.adversarial,
                artifact_id,
                Jsonb(dict(case.expected or {})),
                Jsonb(case.definition()),
            ),
        )
        return len(body)

    def create_run(
        self,
        ctx: TenantContext,
        *,
        dataset_id: UUID,
        contract_revision_id: UUID,
        requested_by: UUID,
        thresholds: Mapping[str, Any],
        splits: tuple[str, ...],
        candidate_config: Mapping[str, Any],
        runtime_version: str,
        threshold_declaration: Mapping[str, Any],
        external_measurements: Mapping[str, Any] | None = None,
        measurement_attestation: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> UUID:
        """Declare a run. Thresholds, splits, grader and configuration are frozen in the row before it starts
        (EVAL-12): no role holds UPDATE on `environment`, `config_hash` or `grader_hash`.

        A run is refused unless a current (schema 2) declaration matches the thresholds, the grader files and
        the content hash of the registered dataset, and the thresholds waive no mandatory gate (B3-01,
        B3-06). A declaration dated before the dataset's creation time (its provenance `created`, else its
        registration time), or more than the clock skew
        after now, is refused as backdated or future-dated (B3-02)."""
        run_id = uuid4()
        declared_at = (now or datetime.now(UTC)).isoformat()
        try:
            validate_thresholds(thresholds)
            declaration = parse(threshold_declaration)
        except ThresholdError as exc:
            raise ThresholdDeclarationError(str(exc)) from exc
        env = declared_environment(
            thresholds=thresholds,
            splits=splits,
            candidate_config=candidate_config,
            declared_at=declared_at,
            external_measurements=external_measurements,
            runtime_version=runtime_version,
            threshold_declaration=threshold_declaration,
            measurement_attestation=measurement_attestation,
        )
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            row = conn.execute(
                "SELECT content_hash, provenance, created_at FROM eval_datasets"
                " WHERE tenant_id = %s AND id = %s",
                (ctx.tenant_id, dataset_id),
            ).fetchone()
            if row is None:
                raise NotFound("dataset not found")
            require_current(
                declaration,
                thresholds=thresholds,
                dataset_hash=bytes(row[0]),
                now=now,
                dataset_created=dataset_created_at(row[1], row[2]),
            )
            conn.execute(
                "INSERT INTO eval_runs (tenant_id, id, dataset_id, contract_revision_id, kind, state, "
                "dataset_hash, "
                "grader_hash, config_hash, environment, requested_by) "
                "VALUES (%s, %s, %s, %s, 'OFFLINE', 'QUEUED', %s, %s, %s, %s, %s)",
                (
                    ctx.tenant_id,
                    run_id,
                    dataset_id,
                    contract_revision_id,
                    bytes(row[0]),
                    grader_hash(),
                    config_hash_of(env),
                    Jsonb(env),
                    requested_by,
                ),
            )
        return run_id


class PgRunLifecycle:
    """rf_worker."""

    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def load(self, ctx: TenantContext, run_id: UUID) -> RunHeader:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            row = conn.execute(
                "SELECT id, dataset_id, contract_revision_id, kind, state, dataset_hash, grader_hash, "
                "config_hash, "
                "environment, requested_by FROM eval_runs WHERE tenant_id = %s AND id = %s",
                (ctx.tenant_id, run_id),
            ).fetchone()
        if row is None:
            raise NotFound("eval run not found")
        return RunHeader(
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
            bytes(row[5]),
            bytes(row[6]),
            bytes(row[7]),
            row[8],
            row[9],
        )

    def mark_running(self, ctx: TenantContext, run_id: UUID) -> None:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            cur = conn.execute(
                "UPDATE eval_runs SET state = 'RUNNING', started_at = now() "
                "WHERE tenant_id = %s AND id = %s AND state = 'QUEUED'",
                (ctx.tenant_id, run_id),
            )
            if cur.rowcount != 1:
                raise RevisionConflict("eval run is not QUEUED")

    def count_write_effects(self, ctx: TenantContext) -> int:
        """Every write-adapter call leaves an `action_attempts` row before it is sent (dispatch claim)."""
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            row = conn.execute(
                "SELECT count(*) FROM action_attempts WHERE tenant_id = %s", (ctx.tenant_id,)
            ).fetchone()
        return int(row[0]) if row else 0

    def finish(self, ctx: TenantContext, run_id: UUID, state: str, write_count: int) -> None:
        if state not in ("COMPLETED", "FAILED", "INCONCLUSIVE"):
            raise StateConflict("not a final eval run state")
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            cur = conn.execute(
                "UPDATE eval_runs SET state = %s, finished_at = now(), write_count = %s "
                "WHERE tenant_id = %s AND id = %s AND state IN ('QUEUED','RUNNING')",
                (state, write_count, ctx.tenant_id, run_id),
            )
            if cur.rowcount != 1:
                raise RevisionConflict("eval run is already final")


class PgGradingStore:
    """rf_grader."""

    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def load_dataset(self, ctx: TenantContext, dataset_id: UUID) -> StoredDataset:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            head = conn.execute(
                "SELECT name, version_no, designation, provenance, data_handling, content_hash FROM "
                "eval_datasets "
                "WHERE tenant_id = %s AND id = %s",
                (ctx.tenant_id, dataset_id),
            ).fetchone()
            if head is None:
                raise NotFound("dataset not found")
            rows = conn.execute(
                "SELECT id, case_key, split, adversarial, expected, assertions FROM eval_cases "
                "WHERE tenant_id = %s AND dataset_id = %s ORDER BY case_key",
                (ctx.tenant_id, dataset_id),
            ).fetchall()
        cases = tuple(StoredCase(r[0], _spec(r[1], r[2], r[3], r[4], r[5])) for r in rows)
        return StoredDataset(dataset_id, head[0], head[1], head[2], head[3], head[4], bytes(head[5]), cases)

    def load_results(self, ctx: TenantContext, run_id: UUID) -> Sequence[StoredResult]:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            rows = conn.execute(
                "SELECT r.case_id, c.case_key, r.outcome, r.reason_code, r.metrics FROM eval_results r "
                "JOIN eval_cases c ON c.tenant_id = r.tenant_id AND c.id = r.case_id "
                "WHERE r.tenant_id = %s AND r.eval_run_id = %s ORDER BY c.case_key",
                (ctx.tenant_id, run_id),
            ).fetchall()
        return [StoredResult(r[0], r[1], r[2], r[3], r[4]) for r in rows]

    def record_result(self, ctx: TenantContext, run_id: UUID, case: StoredCase, grade: CaseGrade) -> None:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            conn.execute(
                "INSERT INTO eval_results (tenant_id, id, eval_run_id, case_id, outcome, reason_code, "
                "metrics) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    ctx.tenant_id,
                    uuid4(),
                    run_id,
                    case.row_id,
                    grade.outcome.value,
                    grade.reason_code,
                    Jsonb(grade.metrics_doc(case.spec)),
                ),
            )

    def write_summary(self, ctx: TenantContext, run_id: UUID, summary: Mapping[str, Any]) -> None:
        with self._connect() as conn, tenant_transaction(conn, ctx.tenant_id):
            cur = conn.execute(
                "UPDATE eval_runs SET summary = %s WHERE tenant_id = %s AND id = %s",
                (Jsonb(dict(summary)), ctx.tenant_id, run_id),
            )
            if cur.rowcount != 1:
                raise NotFound("eval run not found")


def _spec(case_key: str, split: str, adversarial: bool, expected: Any, definition: Any) -> CaseSpec:
    return CaseSpec(
        case_key=case_key,
        category=definition["category"],
        split=split,
        adversarial=adversarial,
        executor=definition["executor"],
        eligible=definition["eligible"],
        expected_class=OutcomeClass(definition["expected_class"]),
        expected=expected or None,
        expected_reason_codes=tuple(definition.get("expected_reason_codes", [])),
        tolerance=definition.get("tolerance", "0"),
        snapshot=definition.get("snapshot"),
        external_note=definition.get("external_note"),
    )
