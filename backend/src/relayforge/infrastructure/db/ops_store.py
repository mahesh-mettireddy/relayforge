"""Operations summary and health detail (API-093, API-003).

Only values this role can measure are reported, each over the stated window, and the sample is part of the
answer. A figure that cannot be measured is `null` with state UNKNOWN, never zero. `rf_api` cannot read the
outbox or the reconcile queue (insert only), so their depth is UNKNOWN until a measurement view exists
(docs/interface-requests/api-handlers-g2.md). Nothing is cached: `freshness` is the time of this request.
"""

from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from relayforge.infrastructure.db.mutations import Caller, StoreError, has_permission, write_audit
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

UNIT_SECONDS = {"m": 60, "h": 3600, "d": 86400}
MIN_WINDOW_SECONDS = 60
MAX_WINDOW_SECONDS = 31 * 86400
UNKNOWN_COUNT = {"value": None, "state": "UNKNOWN"}
UNMEASURED_QUEUES = ("outbox", "reconcile_queue")  # rf_api holds INSERT only on both (migration 0003)


def window_seconds(label: str) -> int:
    """`15m`, `24h`, `7d`. The pattern is checked by the route. The bounds are checked here."""
    seconds = int(label[:-1]) * UNIT_SECONDS[label[-1]]
    if not MIN_WINDOW_SECONDS <= seconds <= MAX_WINDOW_SECONDS:
        raise StoreError(
            "VALIDATION_FAILED",
            "The window is not valid.",
            field_errors=[
                {"field": "window", "code": "OUT_OF_RANGE", "message": "Between 1 minute and 31 days."}
            ],
        )
    return seconds


def _metric(name: str, value: Any, unit: str) -> dict[str, Any]:
    """A measured value, or UNKNOWN with a null value when there was nothing to measure."""
    if value is None:
        return {"name": name, "value": None, "state": "UNKNOWN", "unit": unit}
    text = format(Decimal(value), "f")
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return {"name": name, "value": text, "state": "MEASURED", "unit": unit}


def _ratio(numerator: int, denominator: int) -> Decimal | None:
    if denominator == 0:
        return None
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


class OpsStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def operations(self, caller: Caller, label: str) -> dict[str, Any]:
        tenant = caller.tenant_id
        seconds = window_seconds(label)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "ops:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            start = "now() - make_interval(secs => %s)"
            created = conn.execute(
                f"SELECT count(*) FROM runs WHERE tenant_id = %s AND created_at >= {start}",  # noqa: S608
                (tenant, seconds),
            ).fetchone()
            ended: dict[str, int] = dict(
                conn.execute(
                    "SELECT status, count(*) FROM runs WHERE tenant_id = %s AND terminal_at >= "  # noqa: S608
                    f"{start} GROUP BY status",
                    (tenant, seconds),
                ).fetchall()
            )
            calls = conn.execute(
                "SELECT count(*), count(*) FILTER (WHERE outcome = 'FAILED'),"  # noqa: S608
                " count(*) FILTER (WHERE input_tokens_state = 'UNKNOWN' OR output_tokens_state = 'UNKNOWN'),"
                " sum(input_tokens) FILTER (WHERE input_tokens_state = 'ACTUAL'),"
                " sum(output_tokens) FILTER (WHERE output_tokens_state = 'ACTUAL'),"
                " percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms),"
                " percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)"
                f" FROM model_calls WHERE tenant_id = %s AND started_at >= {start}",
                (tenant, seconds),
            ).fetchone()
            pending = conn.execute(
                "SELECT count(*) FROM approvals WHERE tenant_id = %s AND status = 'PENDING'", (tenant,)
            ).fetchone()
            unknown = conn.execute(
                "SELECT count(*) FROM action_proposals WHERE tenant_id = %s AND status = 'OUTCOME_UNKNOWN'",
                (tenant,),
            ).fetchone()
            open_requests = conn.execute(
                "SELECT count(*) FROM reconciliations WHERE tenant_id = %s"
                " AND state IN ('PERSISTED', 'DELIVERED')",
                (tenant,),
            ).fetchone()
            connectors = conn.execute(
                "SELECT h.connector_revision_id, h.health_state, h.circuit_state FROM connector_health h"
                " JOIN connector_instances c ON c.tenant_id = h.tenant_id"
                " AND c.current_revision_id = h.connector_revision_id WHERE h.tenant_id = %s"
                " ORDER BY h.connector_revision_id LIMIT 500",
                (tenant,),
            ).fetchall()
            modes = [
                r[0]
                for r in conn.execute(
                    "SELECT state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = %s", (tenant,)
                ).fetchall()
            ]
        assert created is not None and calls is not None  # noqa: S101
        assert pending is not None and unknown is not None and open_requests is not None  # noqa: S101
        completed, failed = int(ended.get("COMPLETED", 0)), int(ended.get("FAILED", 0))
        total, failed_calls, unknown_usage = int(calls[0]), int(calls[1]), int(calls[2])
        metrics = [
            _metric("runs_created", int(created[0]), "runs"),
            _metric("runs_completed", completed, "runs"),
            _metric("runs_failed", failed, "runs"),
            _metric("runs_cancelled", int(ended.get("CANCELLED", 0)), "runs"),
            _metric("run_failure_ratio", _ratio(failed, completed + failed), "ratio"),
            _metric("model_calls", total, "calls"),
            _metric("model_calls_failed", failed_calls, "calls"),
            _metric("model_calls_usage_unknown", unknown_usage, "calls"),  # the provider reported no usage
            _metric("model_input_tokens_reported", calls[3], "tokens"),
            _metric("model_output_tokens_reported", calls[4], "tokens"),
            _metric(
                "model_latency_p50",
                Decimal(calls[5]).quantize(Decimal("1")) if calls[5] is not None else None,
                "ms",
            ),
            _metric(
                "model_latency_p95",
                Decimal(calls[6]).quantize(Decimal("1")) if calls[6] is not None else None,
                "ms",
            ),
            _metric("approvals_pending", int(pending[0]), "approvals"),
            _metric("actions_outcome_unknown", int(unknown[0]), "actions"),
        ]
        if "RECONCILE_ONLY" in modes:
            recovery = "DEGRADED"
        else:
            recovery = "OK" if modes else "UNKNOWN"
        return {
            "window": label,
            "sample_count": {"value": int(created[0]), "state": "ACTUAL"},
            "metrics": metrics,
            "queues": [
                {"name": n, "depth": UNKNOWN_COUNT, "oldest_age_seconds": UNKNOWN_COUNT}
                for n in UNMEASURED_QUEUES
            ],
            "connectors": [
                {"connector_revision_id": str(r[0]), "health_state": r[1], "circuit_state": r[2]}
                for r in connectors
            ],
            "recovery_status": {
                "state": recovery,
                "pending_reconciliations": {
                    "value": int(unknown[0]) + int(open_requests[0]),
                    "state": "ACTUAL",
                },
            },
            "freshness": {"computed_at": datetime.now(UTC).isoformat(), "max_age_seconds": 0},
        }

    def health_detail(self, caller: Caller) -> dict[str, Any]:
        tenant = caller.tenant_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "ops:health_detail"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            migrated = conn.execute("SELECT count(*) FROM alembic_version").fetchone()
            states = [
                r[0]
                for r in conn.execute(
                    "SELECT h.health_state FROM connector_health h JOIN connector_instances c"
                    " ON c.tenant_id = h.tenant_id AND c.current_revision_id = h.connector_revision_id"
                    " WHERE h.tenant_id = %s",
                    (tenant,),
                ).fetchall()
            ]
            modes = [
                r[0]
                for r in conn.execute(
                    "SELECT state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = %s", (tenant,)
                ).fetchall()
            ]
            write_audit(
                conn,
                caller,
                "ops.health_detail_read",
                decision="ALLOW",
                rule_ids=["permission:ops:health_detail"],
                data={"components": 7},
            )
        if not states:
            connector = "unknown"
        else:
            connector = next((s for s in ("unavailable", "degraded", "unknown") if s in states), "healthy")
        if not modes:
            recovery = "unknown"
        else:
            recovery = "degraded" if "RECONCILE_ONLY" in modes else "healthy"
        now = datetime.now(UTC).isoformat()
        # The API reaches the database only. The workflow engine, the gateway and the relay are probed by
        # their own processes, so this process reports them unknown rather than guessing.
        states_by_name = (
            ("database", "healthy"),
            ("schema", "healthy" if migrated is not None and migrated[0] >= 1 else "unavailable"),
            ("connectors", connector),
            ("recovery_mode", recovery),
            ("workflow_engine", "unknown"),
            ("model_gateway", "unknown"),
            ("outbox_relay", "unknown"),
        )
        return {"components": [{"name": n, "state": s, "checked_at": now} for n, s in states_by_name]}
