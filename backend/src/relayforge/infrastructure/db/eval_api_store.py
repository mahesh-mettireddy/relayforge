"""Evaluation datasets and runs for the API (API-060..064, TASK-28).

The API only declares and reads. Running and grading belong to the worker (the `EvalRunWorkflow` the relay
starts from the outbox row written here) and the grader role. Nothing here can read a holdout case: the
database hides those rows from `rf_api` (DATA-RLS-07), a dataset is returned with counts and hashes only,
and a
run report names a failing case by key and reason code, never by input or expected result (EVAL-33).

Mappings the contract leaves open, stated once:

* A case input names an artifact (`input_artifact_id`). The artifact holds the case definition document of the
  dataset format (category, executor, eligible, expected_outcome_class, snapshot, tolerance). The request
  supplies the key, split, adversarial flag and expected result. `assertions` are the expected reason codes.
  `artifact_id` instead names an artifact holding `{"cases": [<case document>, ...]}`.
* Case and holdout counts are written into the dataset provenance at creation (`_relayforge_counts`), because
  `rf_api` cannot count holdout rows. The key is part of the content hash and is not returned in `provenance`.
* Only OFFLINE runs execute today. The thresholds, runtime and app version are deployment configuration.
"""

import json
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.evaluation.dataset import DatasetBundle, DatasetError, parse_case
from relayforge.domain.errors import DomainError, NotFound
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.evaluation import PgEvalAdmin

COUNTS_KEY = "_relayforge_counts"
MAX_ARTIFACT_BYTES = 262_144
RUN_SPLITS = ("TRAIN_DEV", "HOLDOUT")
USABLE_CONNECTOR = ("VALIDATED", "SHADOW_READY", "ACTIVE")


@dataclass(frozen=True)
class EvalSettings:
    """Deployment configuration of the evaluation routes. `thresholds` is the owner's declared file."""

    thresholds: Mapping[str, Any] | None
    runtime_version: str
    app_version: str
    # The verified declaration of the threshold file (EVAL-12). It is frozen into each run's environment.
    threshold_declaration: Mapping[str, Any] | None = None
    # Measurements of the external metrics, attached only after `load_measurement_set` verified them (B3-04).
    external_measurements: Mapping[str, Any] | None = None
    measurement_attestation: Mapping[str, Any] | None = None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The request is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


def _percent(passed: int, total: int) -> str | None:
    if total == 0:
        return None
    return str((Decimal(passed) / Decimal(total)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN))


def summarize(report: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The contract's EvalSummary from the stored report. The verdict and its reasons travel in
    `known_limitations`, the only free-text list of the contract's summary."""
    if not report:
        return None
    per_case = list(report.get("per_case", []))
    counts = report.get("counts", {})
    decision = report.get("decision_inputs", {})
    total = int(counts.get("cases", len(per_case)))
    passed = int(counts.get("pass", 0))
    failures = [
        {"case_key": c["case_id"], "outcome": c["outcome"], "reason_code": c.get("reason_code")}
        for c in per_case
        if c.get("outcome") in ("FAIL", "INCONCLUSIVE", "ERROR")
    ][:200]
    critical = sum(
        1 for t in decision.get("threshold_results", []) if t.get("required") and t.get("result") == "FAIL"
    )
    notes = [str(n)[:500] for n in report.get("known_limitations", [])]
    verdict = [
        f"VERDICT:{decision.get('verdict', 'UNKNOWN')}",
        *[f"REASON:{r}" for r in decision.get("reasons", [])],
    ]
    return {
        "denominator": total,
        "passed": passed,
        "failed": int(counts.get("fail", 0)),
        "inconclusive": int(counts.get("inconclusive", 0)),
        "errored": int(counts.get("error", 0)),
        "pass_rate": _percent(passed, total),
        "critical_failures": critical,
        "case_failures": failures,
        "baseline": None,
        "usage": None,
        "known_limitations": [*verdict, *notes][:50],
    }


class EvalApiStore:
    def __init__(self, connect: ConnectionProvider, settings: EvalSettings) -> None:
        self._connect = connect
        self._settings = settings
        self._mutations = Mutator(connect)

    # ------------------------------------------------------------------ datasets

    def list_datasets(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ""
        params: list[Any] = [caller.tenant_id]
        if after is not None:
            where = " AND (d.created_at, d.id) < (%s, %s)"
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "eval:read")
            rows = conn.execute(
                "SELECT d.id, d.name, d.version_no, d.content_hash, d.designation, d.provenance, d.data_handling,"  # noqa: S608
                " d.created_by, d.created_at, (SELECT count(*) FROM eval_cases c WHERE c.tenant_id = d.tenant_id"
                " AND c.dataset_id = d.id) FROM eval_datasets d WHERE d.tenant_id = %s"
                + where
                + " ORDER BY d.created_at DESC, d.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [self._dataset(r) for r in page], ((page[-1][8], page[-1][0]) if len(rows) > limit else None)

    @staticmethod
    def _dataset(r: tuple[Any, ...]) -> dict[str, Any]:
        stored = dict(r[5])
        counts = stored.pop(COUNTS_KEY, None)
        # Provenance is free JSON in the database. The contract names `source` and `description` only.
        source = stored.get("source") or stored.get("generator") or stored.get("author") or "unknown"
        provenance: dict[str, Any] = {"source": str(source)[:200]}
        if isinstance(stored.get("description"), str):
            provenance["description"] = stored["description"][:1000]
        visible = int(
            r[9]
        )  # rf_api cannot see holdout rows, so a dataset without recorded counts shows only these
        return {
            "id": str(r[0]),
            "name": r[1],
            "version_no": int(r[2]),
            "content_hash": bytes(r[3]).hex(),
            "designation": r[4],
            "provenance": provenance,
            "data_handling": r[6],
            "case_count": int(counts["cases"]) if counts else visible,
            "holdout_count": int(counts["holdout"]) if counts else 0,
            "created_by": str(r[7]),
            "created_at": _iso(r[8]),
        }

    def create_dataset(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            docs = self._case_documents(conn, tenant, body)
            try:
                cases = tuple(parse_case(d) for d in docs)
            except DatasetError as exc:
                raise _invalid("cases", "CASE_NOT_VALID", str(exc)[:200]) from exc
            keys = [c.case_key for c in cases]
            if len(set(keys)) != len(keys):
                raise _invalid("cases", "DUPLICATE_CASE_KEY", "Case keys must be unique within a dataset.")
            latest = conn.execute(
                "SELECT COALESCE(max(version_no), 0) FROM eval_datasets WHERE tenant_id = %s AND name = %s",
                (tenant, body["name"]),
            ).fetchone()
            version_no = int(latest[0] if latest else 0) + 1
            provenance = {
                **body["provenance"],
                COUNTS_KEY: {"cases": len(cases), "holdout": sum(c.split == "HOLDOUT" for c in cases)},
            }
            bundle = DatasetBundle(
                name=body["name"],
                version_no=version_no,
                designation=body["designation"],
                provenance=provenance,
                data_handling=body["data_handling"],
                thresholds={},
                cases=cases,
            )
            admin = PgEvalAdmin(
                lambda: nullcontext(conn)
            )  # the caller's transaction: one commit with the key row
            try:
                with conn.transaction():
                    dataset_id = admin.register_dataset(self._ctx(caller), bundle, caller.principal_id)
            except pgerr.UniqueViolation as exc:
                raise StoreError("REVISION_CONFLICT", "The dataset version changed. Try again.") from exc
            row = conn.execute(
                "SELECT d.id, d.name, d.version_no, d.content_hash, d.designation, d.provenance, d.data_handling,"
                " d.created_by, d.created_at, 0 FROM eval_datasets d WHERE d.tenant_id = %s AND d.id = %s",
                (tenant, dataset_id),
            ).fetchone()
            assert row is not None  # noqa: S101
            return Done(
                201,
                self._dataset(row),
                "eval_dataset",
                dataset_id,
                {
                    "name": body["name"],
                    "version_no": version_no,
                    "cases": len(cases),
                    "content_hash": bytes(bundle.content_hash).hex(),
                },
            )

        return self._mutations.run(
            caller,
            permission="eval:write",
            event="eval_dataset.created",
            operation="POST /v1/eval-datasets",
            key=key,
            request=body,
            work=work,
        )

    def _case_documents(self, conn: Any, tenant: UUID, body: Mapping[str, Any]) -> list[dict[str, Any]]:
        if body.get("artifact_id") is not None:
            doc = self._artifact_json(conn, tenant, UUID(str(body["artifact_id"])), "artifact_id")
            cases = doc.get("cases")
            if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) for c in cases):
                raise _invalid(
                    "artifact_id", "NO_CASES", 'The artifact must hold {"cases": [<case document>, ...]}.'
                )
            return list(cases)
        out: list[dict[str, Any]] = []
        for i, case in enumerate(body["cases"]):
            doc = self._artifact_json(
                conn, tenant, UUID(str(case["input_artifact_id"])), f"cases.{i}.input_artifact_id"
            )
            out.append(
                {
                    **doc,
                    "case_id": case["case_key"],
                    "split": case["split"],
                    "adversarial": bool(case.get("adversarial", False)),
                    "expected": case["expected"],
                    "expected_reason_codes": list(case["assertions"]),
                }
            )
        return out

    @staticmethod
    def _artifact_json(conn: Any, tenant: UUID, artifact_id: UUID, field: str) -> dict[str, Any]:
        row = conn.execute(
            "SELECT a.content_type, a.byte_size, b.content FROM artifacts a JOIN artifact_blobs b"
            " ON b.tenant_id = a.tenant_id AND b.artifact_id = a.id"
            " WHERE a.tenant_id = %s AND a.id = %s AND a.state = 'ACTIVE'",
            (tenant, artifact_id),
        ).fetchone()
        if row is None:
            raise _invalid(field, "ARTIFACT_NOT_FOUND", "No active artifact with this id in the workspace.")
        if row[0] != "application/json" or int(row[1]) > MAX_ARTIFACT_BYTES:
            raise _invalid(
                field, "ARTIFACT_NOT_JSON", "The artifact must be application/json of at most 256 KiB."
            )
        try:
            doc = json.loads(bytes(row[2]))
        except ValueError as exc:
            raise _invalid(field, "ARTIFACT_NOT_JSON", "The artifact is not valid JSON.") from exc
        if not isinstance(doc, dict):
            raise _invalid(field, "ARTIFACT_NOT_JSON", "The artifact must hold a JSON object.")
        return doc

    # ------------------------------------------------------------------ runs

    def create_run(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if body["kind"] != "OFFLINE":
                raise _invalid(
                    "kind", "KIND_NOT_SUPPORTED", "Only OFFLINE evaluation runs are executed today."
                )
            for extra in ("baseline_run_id", "snapshot_ref"):
                if body.get(extra) is not None:
                    raise _invalid(
                        extra,
                        "NOT_SUPPORTED",
                        "Baseline comparison and replay snapshots are not available yet.",
                    )
            if self._settings.thresholds is None or self._settings.threshold_declaration is None:
                raise StoreError(
                    "SERVICE_UNAVAILABLE", "The evaluation thresholds and their declaration are not configured."
                )
            dataset = conn.execute(
                "SELECT 1 FROM eval_datasets WHERE tenant_id = %s AND id = %s", (tenant, body["dataset_id"])
            ).fetchone()
            revision = conn.execute(
                "SELECT 1 FROM contract_revisions WHERE tenant_id = %s AND id = %s",
                (tenant, body["contract_revision_id"]),
            ).fetchone()
            if dataset is None or revision is None:
                raise StoreError("NOT_FOUND", "The dataset or the contract revision was not found.")
            unvalidated = conn.execute(
                "SELECT 1 FROM contract_revision_capabilities x JOIN capabilities c ON c.tenant_id = x.tenant_id"
                " AND c.id = x.capability_id JOIN connector_revisions r ON r.tenant_id = c.tenant_id"
                " AND r.id = c.connector_revision_id WHERE x.tenant_id = %s AND x.contract_revision_id = %s"
                " AND r.lifecycle_state <> ALL(%s) LIMIT 1",
                (tenant, body["contract_revision_id"], list(USABLE_CONNECTOR)),
            ).fetchone()
            if unvalidated is not None:
                raise StoreError(
                    "CONNECTOR_NOT_VALIDATED", "A connector of the contract revision is not validated."
                )
            admin = PgEvalAdmin(lambda: nullcontext(conn))
            try:
                run_id = admin.create_run(
                    self._ctx(caller),
                    dataset_id=UUID(str(body["dataset_id"])),
                    contract_revision_id=UUID(str(body["contract_revision_id"])),
                    requested_by=caller.principal_id,
                    thresholds=self._settings.thresholds,
                    splits=RUN_SPLITS,
                    candidate_config={
                        "mode": "deterministic-shadow-path",
                        "app_version": self._settings.app_version,
                    },
                    runtime_version=self._settings.runtime_version,
                    threshold_declaration=self._settings.threshold_declaration,
                    external_measurements=self._settings.external_measurements,
                    measurement_attestation=self._settings.measurement_attestation,
                )
            except NotFound as exc:
                raise StoreError("NOT_FOUND", "The dataset was not found.") from exc
            except DomainError as exc:
                raise StoreError("VALIDATION_FAILED", str(exc)[:200]) from exc
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, kind, workflow_id, subject_type, subject_id, payload, state)"
                " VALUES (%s, %s, 'START_EVAL_RUN', %s, 'EVAL_RUN', %s, %s, 'PENDING')",
                (tenant, uuid4(), f"eval:{tenant}:{run_id}", run_id, Jsonb({})),
            )
            return Done(
                202,
                {"eval_run_id": str(run_id), "status_link": f"/v1/eval-runs/{run_id}"},
                "eval_run",
                run_id,
                {"dataset_id": str(body["dataset_id"]), "kind": body["kind"]},
            )

        return self._mutations.run(
            caller,
            permission="eval:run",
            event="eval_run.requested",
            operation="POST /v1/eval-runs",
            key=key,
            request=body,
            work=work,
            # A scoped evaluator holds eval:run for one named dataset. A tenant-wide grant still matches.
            resource_id=UUID(str(body["dataset_id"])),
        )

    _RUN = (
        "SELECT r.id, r.dataset_id, r.contract_revision_id, r.kind, r.state, r.dataset_hash, r.grader_hash,"
        " r.config_hash, r.snapshot_ref, r.baseline_run_id, r.replay_marker, r.write_count, r.summary,"
        " r.environment, r.started_at, r.finished_at, r.requested_by, r.created_at, r.updated_at, r.revision"
        " FROM eval_runs r WHERE r.tenant_id = %s"
    )

    def list_runs(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        dataset_id: UUID | None,
        state: str | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ""
        params: list[Any] = [caller.tenant_id]
        for clause, value in ((" AND r.dataset_id = %s", dataset_id), (" AND r.state = %s", state)):
            if value is not None:
                where += clause
                params.append(value)
        if after is not None:
            where += " AND (r.created_at, r.id) < (%s, %s)"
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "eval:read")
            rows = conn.execute(
                self._RUN + where + " ORDER BY r.created_at DESC, r.id DESC LIMIT %s", params
            ).fetchall()
        page = rows[:limit]
        return [self._run_summary(r) for r in page], (
            (page[-1][17], page[-1][0]) if len(rows) > limit else None
        )

    def get_run(self, caller: Caller, run_id: UUID) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "eval:read")
            row = conn.execute(self._RUN + " AND r.id = %s", (caller.tenant_id, run_id)).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The evaluation run was not found.")
        env = row[13]
        config = env.get("candidate_config", {})
        profile = config.get("model_profile_id")
        return {
            "id": str(row[0]),
            "dataset_id": str(row[1]),
            "contract_revision_id": str(row[2]),
            "kind": row[3],
            "state": row[4],
            "dataset_hash": bytes(row[5]).hex(),
            "grader_hash": bytes(row[6]).hex(),
            "config_hash": bytes(row[7]).hex(),
            "snapshot_ref": str(row[8]) if row[8] else None,
            "baseline_run_id": str(row[9]) if row[9] else None,
            "replay_marker": bool(row[10]),
            "write_count": int(row[11]),
            "summary": summarize(row[12]),
            "environment": {
                "app_version": str(config.get("app_version") or "unknown")[:100],
                "runtime": str(env.get("runtime_version") or "unknown")[:100],
                "model_profile_id": str(profile) if profile else None,
            },
            "started_at": _iso(row[14]),
            "finished_at": _iso(row[15]),
            "requested_by": str(row[16]),
            "created_at": _iso(row[17]),
            "updated_at": _iso(row[18]),
            "revision": int(row[19]),
        }

    @staticmethod
    def _run_summary(r: tuple[Any, ...]) -> dict[str, Any]:
        summary = summarize(r[12])
        return {
            "id": str(r[0]),
            "dataset_id": str(r[1]),
            "contract_revision_id": str(r[2]),
            "kind": r[3],
            "state": r[4],
            "baseline_run_id": str(r[9]) if r[9] else None,
            "denominator": summary["denominator"] if summary else None,
            "passed": summary["passed"] if summary else None,
            "started_at": _iso(r[14]),
            "finished_at": _iso(r[15]),
            "created_at": _iso(r[17]),
            "updated_at": _iso(r[18]),
            "revision": int(r[19]),
        }

    @staticmethod
    def _ctx(caller: Caller) -> TenantContext:
        return TenantContext(TenantId(caller.tenant_id), PrincipalId(caller.principal_id), caller.request_id)

    @staticmethod
    def _require(conn: "psycopg.Connection[TupleRow]", caller: Caller, permission: str) -> None:
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
