"""Run admission, run reads and command acceptance on PostgreSQL (LLD 14.1, STM-D-01, OBX-I-02, DATA-CAS-04).

Every method opens one explicit transaction with the tenant set first (DATA-RLS-03). Admission and command
acceptance write everything they own in that one transaction: the idempotency key, the run or command row, the
run event, the audit event, the outbox row and the reconcile-queue rows. A rolled back attempt leaves nothing.
The API role has no SELECT on `outbox` and `reconcile_queue`, so those inserts never use RETURNING.

The relay consumes `START_RUN` and `SIGNAL_COMMAND` with the workflow ID from `run_workflow_id`.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import psycopg
from jsonschema import Draft202012Validator
from psycopg.errors import UniqueViolation
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.domain.command import CAS_OPTIONAL, CommandType
from relayforge.infrastructure.db import idempotency
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

NOTIFY_CHANNEL = "rf_run_events"
RUN_OPERATION = "POST /v1/runs"
BUDGET_KINDS = frozenset(
    {"TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES"}
)
TERMINAL_STATUSES = ("COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED")
RUN_START_GRACE_SECONDS = 60
RUN_LIVENESS_SECONDS = 900
COMMAND_UNAPPLIED_SECONDS = 60
MAX_FIELD_ERRORS = 20
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_DECIMAL = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")

PERMISSION_FOR_COMMAND: Mapping[CommandType, str] = {
    CommandType.PAUSE: "run:steer",
    CommandType.RESUME: "run:steer",
    CommandType.CLARIFY: "run:steer",
    CommandType.REVISE_GOAL: "run:steer",
    CommandType.REPLAN: "run:steer",
    CommandType.CANCEL: "run:cancel",
    CommandType.REVOKE_CAPABILITY: "run:revoke_capability",
    CommandType.ADJUST_BUDGET: "run:adjust_budget",
}


def run_workflow_id(tenant_id: UUID, run_id: UUID) -> str:
    """OBX-03: derived from tenant and run only, canonical lowercase hyphenated UUIDs."""
    return f"rf-run-{tenant_id}-{run_id}"


class RunError(Exception):
    """A request failed a business check. `code` is an API_CONTRACTS error code, mapped to HTTP by the API."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        field_errors: Sequence[dict[str, str]] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.field_errors = list(field_errors)


@dataclass(frozen=True)
class Caller:
    tenant_id: UUID
    principal_id: UUID
    request_id: str


@dataclass(frozen=True)
class Outcome:
    status: int
    body: dict[str, Any]
    replayed: bool


@dataclass(frozen=True)
class RunFilter:
    status: str | None = None
    contract_id: UUID | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None
    text: str | None = None


@dataclass
class _Budgets:
    rows: list[tuple[str, Decimal, str | None, Decimal | None]] = field(default_factory=list)


def link(path: str) -> dict[str, str]:
    return {"href": path}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


RUN_COLUMNS = """r.id, r.contract_revision_id, r.mode, r.status, r.status_reason, r.pause_requested,
  r.pause_reason,
  r.goal, r.goal_revision, r.current_plan_revision, r.active_step_id,
  (SELECT count(*) FROM commands c WHERE c.tenant_id = r.tenant_id AND c.run_id = r.id
      AND c.state IN ('PERSISTED','DELIVERED')),
  r.unresolved_effect_count, r.applied_command_seq, r.last_event_sequence, r.control_revision,
  (SELECT coalesce(json_agg(json_build_object('kind', b.kind, 'limit', b.limit_value::text,
      'reserved', b.reserved::text, 'consumed', b.consumed::text,
      'unknown_usage_charged', b.unknown_usage_charged::text, 'currency', b.currency)
      ORDER BY b.kind), '[]'::json)
     FROM run_budgets b WHERE b.tenant_id = r.tenant_id AND b.run_id = r.id),
  r.created_at, r.updated_at, r.terminal_at, now()"""


def _run_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    run_id = row[0]
    base = f"/v1/runs/{run_id}"
    return {
        "id": str(run_id),
        "contract_revision_id": str(row[1]),
        "mode": row[2],
        "status": row[3],
        "status_reason": row[4],
        "pause_requested": row[5],
        "pause_reason": row[6],
        "goal": row[7],
        "goal_revision": int(row[8]),
        "current_plan_revision": row[9],
        "active_step_id": str(row[10]) if row[10] is not None else None,
        "pending_command_count": int(row[11]),
        "unresolved_effect_count": int(row[12]),
        "applied_command_seq": int(row[13]),
        "last_event_sequence": int(row[14]),
        "revision": int(row[15]),
        "budgets": row[16],
        "created_at": _iso(row[17]),
        "updated_at": _iso(row[18]),
        "terminal_at": _iso(row[19]),
        "projected_at": _iso(row[20]),
        "links": {
            "self": link(base),
            "events": link(f"{base}/events"),
            "actions": link(f"{base}/actions"),
            "context": link(f"{base}/context"),
            "artifacts": link(f"{base}/artifacts"),
            "commands": link(f"{base}/commands"),
        },
    }


COMMAND_COLUMNS = (
    "command_id, command_seq, command_type, state, reject_reason_code, created_at, delivered_at,"
    " resolved_at, run_id"
)


def _command_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "command_id": str(row[0]),
        "command_seq": int(row[1]),
        "type": row[2],
        "state": row[3],
        "reject_reason_code": row[4],
        "created_at": _iso(row[5]),
        "delivered_at": _iso(row[6]),
        "resolved_at": _iso(row[7]),
        "delivery": "DELIVERED" if row[6] is not None else "PENDING",
        "links": {"run": link(f"/v1/runs/{row[8]}")},
    }


def _decimal(value: Any) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


class RunStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    # ---- authorization (default deny) -------------------------------------------------------------------
    def has_permission(
        self, tenant_id: UUID, principal_id: UUID, permission: str, resource_id: UUID | None = None
    ) -> bool:
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            return self._has_permission(conn, tenant_id, principal_id, permission, resource_id)

    @staticmethod
    def _has_permission(
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        principal_id: UUID,
        permission: str,
        resource_id: UUID | None,
    ) -> bool:
        row = conn.execute(
            "SELECT 1 FROM grants WHERE tenant_id = %s AND principal_id = %s AND permission = %s"
            " AND status = 'ACTIVE' AND (expires_at IS NULL OR expires_at > now())"
            " AND (resource_id IS NULL OR resource_id = %s) LIMIT 1",
            (tenant_id, principal_id, permission, resource_id),
        ).fetchone()
        return row is not None

    # ---- reads ------------------------------------------------------------------------------------------
    def get_run(self, tenant_id: UUID, run_id: UUID) -> dict[str, Any] | None:
        """One statement, so the revision, the last event sequence and the counters share one snapshot."""
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            row = conn.execute(
                f"SELECT {RUN_COLUMNS} FROM runs r WHERE r.tenant_id = %s AND r.id = %s",  # noqa: S608
                (tenant_id, run_id),
            ).fetchone()
        return _run_dict(row) if row is not None else None

    def list_runs(
        self, tenant_id: UUID, limit: int, after: tuple[datetime, UUID] | None, flt: RunFilter
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["r.tenant_id = %s"]
        params: list[Any] = [tenant_id]
        if flt.status is not None:
            where.append("r.status = %s")
            params.append(flt.status)
        if flt.contract_id is not None:
            where.append(
                "r.contract_revision_id IN (SELECT cr.id FROM contract_revisions cr"
                " WHERE cr.tenant_id = r.tenant_id AND cr.contract_id = %s)"
            )
            params.append(flt.contract_id)
        if flt.created_from is not None:
            where.append("r.created_at >= %s")
            params.append(flt.created_from)
        if flt.created_to is not None:
            where.append("r.created_at <= %s")
            params.append(flt.created_to)
        if flt.text:
            where.append("r.goal ILIKE %s ESCAPE '\\'")
            params.append(_like(flt.text))
        if after is not None:
            where.append("(r.created_at, r.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            rows = conn.execute(
                f"SELECT {RUN_COLUMNS} FROM runs r"  # noqa: S608
                f" WHERE {' AND '.join(where)} ORDER BY r.created_at DESC, r.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        items = [_run_dict(r) for r in page]
        nxt = (page[-1][17], page[-1][0]) if len(rows) > limit else None
        return items, nxt

    def list_commands(
        self, tenant_id: UUID, run_id: UUID, limit: int, after_seq: int | None, state: str | None
    ) -> tuple[list[dict[str, Any]], int | None]:
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            if (
                conn.execute(
                    "SELECT 1 FROM runs WHERE tenant_id = %s AND id = %s", (tenant_id, run_id)
                ).fetchone()
                is None
            ):
                raise RunError("NOT_FOUND", "The run was not found.")
            where = ["tenant_id = %s", "run_id = %s"]
            params: list[Any] = [tenant_id, run_id]
            if state is not None:
                where.append("state = %s")
                params.append(state)
            if after_seq is not None:
                where.append("command_seq > %s")
                params.append(after_seq)
            params.append(limit + 1)
            rows = conn.execute(
                f"SELECT {COMMAND_COLUMNS} FROM commands WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY command_seq LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [_command_dict(r) for r in page], (int(page[-1][1]) if len(rows) > limit else None)

    # ---- admission (API-040) ----------------------------------------------------------------------------
    def admit_run(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        tenant, principal = caller.tenant_id, caller.principal_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            row_id, replay = self._begin_key(
                conn, caller, RUN_OPERATION, key, idempotency.request_hash(RUN_OPERATION, body)
            )
            if replay is not None:
                return Outcome(replay.status, replay.body, True)
            assert row_id is not None  # noqa: S101
            contract = conn.execute(
                "SELECT state, default_mode, input_schema, budgets FROM contract_revisions"
                " WHERE tenant_id = %s AND id = %s",
                (tenant, body["contract_revision"]),
            ).fetchone()
            if contract is None:
                raise RunError("NOT_FOUND", "The contract revision was not found.")
            state, default_mode, input_schema, contract_budgets = contract
            if state != "PUBLISHED":
                raise RunError(
                    "VALIDATION_FAILED",
                    "The contract revision is not published.",
                    field_errors=[
                        {
                            "field": "contract_revision",
                            "code": "NOT_PUBLISHED",
                            "message": "Only a published contract revision can run.",
                        }
                    ],
                )
            mode = body["mode"]
            if mode == "live" and default_mode != "live":
                raise RunError("MODE_FORBIDS_WRITE", "The contract revision does not allow live mode.")
            if mode == "live":
                self._require_activation(conn, tenant, body["contract_revision"])
            self._validate_inputs(input_schema, body["inputs"])
            settings = conn.execute(
                "SELECT max_concurrent_runs, max_runs_per_hour, run_budget_ceilings FROM workspace_settings"
                " WHERE tenant_id = %s FOR UPDATE",
                (tenant,),
            ).fetchone()
            budgets = self._plan_budgets(
                contract_budgets, settings[2] if settings else {}, body.get("budgets") or {}
            )
            if settings is not None:
                self._check_quota(conn, tenant, settings[0], settings[1])

            run_id = uuid.uuid4()
            try:
                conn.execute(
                    "INSERT INTO runs (tenant_id, id, workflow_id, contract_revision_id, mode, status, goal,"
                    " input_refs,"
                    " submission_operation, submission_key, request_hash, requested_by, last_event_sequence)"
                    " VALUES (%s,%s,%s,%s,%s,'QUEUED',%s,%s,%s,%s,%s,%s,1)",
                    (
                        tenant,
                        run_id,
                        run_workflow_id(tenant, run_id),
                        body["contract_revision"],
                        mode,
                        body["goal"],
                        Jsonb({"inputs": body["inputs"]}),
                        RUN_OPERATION,
                        f"{principal}:{key}",
                        idempotency.request_hash(RUN_OPERATION, body),
                        principal,
                    ),
                )
            except UniqueViolation as exc:  # the key row expired and was purged, the run still holds the key
                raise RunError("IDEMPOTENCY_KEY_REUSED", "The idempotency key was used before.") from exc
            for kind, limit_value, currency, ceiling in budgets.rows:
                conn.execute(
                    "INSERT INTO run_budgets (tenant_id, run_id, kind, limit_value, currency, ceiling)"
                    " VALUES (%s,%s,%s,%s,%s,%s)",
                    (tenant, run_id, kind, limit_value, currency, ceiling),
                )
            data = {"status": "QUEUED", "mode": mode, "contract_revision_id": str(body["contract_revision"])}
            self._event(conn, tenant, run_id, 1, "run.created", 1, data)
            self._audit(conn, caller, "run.admitted", run_id, ["permission:run:create"], data)
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, payload, state)"
                " VALUES (%s,%s,%s,'START_RUN',%s,%s,'PENDING')",
                (tenant, uuid.uuid4(), run_id, run_workflow_id(tenant, run_id), Jsonb({})),
            )
            self._reconcile(conn, tenant, "RUN_START", run_id, run_id, RUN_START_GRACE_SECONDS)
            self._reconcile(conn, tenant, "RUN_LIVENESS", run_id, run_id, RUN_LIVENESS_SECONDS)
            response = {
                "run_id": str(run_id),
                "status": "QUEUED",
                "status_link": link(f"/v1/runs/{run_id}"),
                "events_link": link(f"/v1/runs/{run_id}/events"),
                "revision": 1,
            }
            idempotency.complete(conn, tenant, row_id, 202, response, "run", run_id)
            self._notify(conn, tenant, run_id)
            return Outcome(202, response, False)

    # ---- command acceptance (API-043, API-044) ----------------------------------------------------------
    def accept_command(
        self,
        caller: Caller,
        run_id: UUID,
        key: str,
        operation: str,
        command: CommandType,
        expected_control_revision: int | None,
        payload: dict[str, Any],
    ) -> Outcome:
        tenant, principal = caller.tenant_id, caller.principal_id
        permission = PERMISSION_FOR_COMMAND[command]
        request = {
            "type": command.value,
            "expected_control_revision": expected_control_revision,
            "payload": payload,
        }
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not self._has_permission(conn, tenant, principal, permission, run_id):
                raise RunError("FORBIDDEN", "The caller lacks the permission for this command.")
            if (
                conn.execute(
                    "SELECT 1 FROM runs WHERE tenant_id = %s AND id = %s", (tenant, run_id)
                ).fetchone()
                is None
            ):
                raise RunError("NOT_FOUND", "The run was not found.")
            if expected_control_revision is None and command not in CAS_OPTIONAL:
                raise RunError(
                    "VALIDATION_FAILED",
                    "expected_control_revision is required for this command.",
                    field_errors=[
                        {
                            "field": "expected_control_revision",
                            "code": "REQUIRED",
                            "message": "Required for this command type.",
                        }
                    ],
                )
            row_id, replay = self._begin_key(
                conn, caller, operation, key, idempotency.request_hash(operation, request)
            )
            if replay is not None:
                return Outcome(replay.status, replay.body, True)
            assert row_id is not None  # noqa: S101
            self._precheck_payload(conn, tenant, run_id, command, payload)
            reason = (
                payload.get("reason")
                if command in (CommandType.PAUSE, CommandType.CANCEL, CommandType.REPLAN)
                else None
            )
            seq_row = conn.execute(
                "UPDATE runs SET command_seq_next = command_seq_next + 1,"
                " last_event_sequence = last_event_sequence + 1,"
                " pause_requested = pause_requested OR %s,"
                " cancel_requested_at = CASE WHEN %s THEN coalesce(cancel_requested_at, now())"
                " ELSE cancel_requested_at END,"
                " cancel_reason = CASE WHEN %s THEN coalesce(cancel_reason, %s) ELSE cancel_reason END,"
                " updated_at = now()"
                " WHERE tenant_id = %s AND id = %s AND terminal_at IS NULL"
                " AND (%s::bigint IS NULL OR control_revision = %s)"
                " RETURNING command_seq_next - 1, last_event_sequence, control_revision",
                (
                    command is CommandType.PAUSE,
                    command is CommandType.CANCEL,
                    command is CommandType.CANCEL,
                    reason,
                    tenant,
                    run_id,
                    expected_control_revision,
                    expected_control_revision,
                ),
            ).fetchone()
            if seq_row is None:
                self._explain_rejection(conn, tenant, run_id, expected_control_revision)
            assert seq_row is not None  # noqa: S101
            command_seq, event_seq, control_revision = int(seq_row[0]), int(seq_row[1]), int(seq_row[2])
            command_row_id, command_id = uuid.uuid4(), uuid.uuid4()
            created = conn.execute(
                "INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state,"
                " expected_control_revision, payload, request_hash, requested_by, reason)"
                " VALUES (%s,%s,%s,%s,%s,%s,'PERSISTED',%s,%s,%s,%s,%s) RETURNING created_at",
                (
                    tenant,
                    command_row_id,
                    run_id,
                    command_id,
                    command_seq,
                    command.value,
                    expected_control_revision,
                    Jsonb(payload),
                    idempotency.request_hash(operation, request),
                    principal,
                    reason,
                ),
            ).fetchone()
            assert created is not None  # noqa: S101
            if command is CommandType.REVOKE_CAPABILITY:
                conn.execute(
                    "INSERT INTO run_capability_revocations (tenant_id, run_id, capability_id, command_id,"
                    " revoked_by, reason)"
                    " VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (tenant, run_id, payload["capability_id"], command_id, principal, payload["reason"]),
                )
            data = {"command_id": str(command_id), "command_seq": command_seq, "type": command.value}
            self._event(conn, tenant, run_id, event_seq, "command.accepted", control_revision, data)
            self._audit(conn, caller, "command.accepted", run_id, [f"permission:{permission}"], data)
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, command_id, payload, state)"
                " VALUES (%s,%s,%s,'SIGNAL_COMMAND',%s,%s,%s,'PENDING')",
                (
                    tenant,
                    uuid.uuid4(),
                    run_id,
                    run_workflow_id(tenant, run_id),
                    command_id,
                    Jsonb({"watermark": command_seq}),
                ),
            )
            self._reconcile(
                conn, tenant, "COMMAND_UNAPPLIED", command_row_id, run_id, COMMAND_UNAPPLIED_SECONDS
            )
            response = _command_dict(
                (command_id, command_seq, command.value, "PERSISTED", None, created[0], None, None, run_id)
            )
            idempotency.complete(conn, tenant, row_id, 202, response, "command", command_id)
            self._notify(conn, tenant, run_id)
            return Outcome(202, response, False)

    # ---- helpers ----------------------------------------------------------------------------------------
    @staticmethod
    def _begin_key(
        conn: "psycopg.Connection[TupleRow]", caller: Caller, operation: str, key: str, req_hash: bytes
    ) -> tuple[UUID | None, idempotency.StoredResponse | None]:
        try:
            return idempotency.begin(conn, caller.tenant_id, caller.principal_id, operation, key, req_hash)
        except idempotency.IdempotencyKeyReused as exc:
            raise RunError(
                "IDEMPOTENCY_KEY_REUSED", "The idempotency key was used with a different request."
            ) from exc
        except idempotency.IdempotencyInProgress as exc:
            raise RunError(
                "IDEMPOTENCY_IN_PROGRESS", "A request with this idempotency key is still in progress."
            ) from exc

    @staticmethod
    def _require_activation(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, contract_revision: UUID
    ) -> None:
        rows = conn.execute(
            "SELECT status, expires_at > now() FROM activations"
            " WHERE tenant_id = %s AND contract_revision_id = %s",
            (tenant, contract_revision),
        ).fetchall()
        if any(status == "ACTIVE" and live for status, live in rows):
            return
        if rows:
            raise RunError("ACTIVATION_STALE", "The activation is stale, revoked or expired.")
        raise RunError("ACTIVATION_REQUIRED", "Live mode needs a current activation.")

    @staticmethod
    def _validate_inputs(schema: Any, inputs: dict[str, Any]) -> None:
        errors = sorted(
            Draft202012Validator(schema).iter_errors(inputs), key=lambda e: list(map(str, e.absolute_path))
        )
        if not errors:
            return
        # Messages are fixed text. They never repeat the submitted value (no PII in errors, INV-12).
        fields = [
            {
                "field": ".".join(["inputs", *map(str, e.absolute_path)]),
                "code": str(e.validator).upper(),
                "message": "The value does not satisfy the contract input schema.",
            }
            for e in errors[:MAX_FIELD_ERRORS]
        ]
        raise RunError(
            "VALIDATION_FAILED", "The inputs do not satisfy the contract input schema.", field_errors=fields
        )

    @staticmethod
    def _plan_budgets(contract_budgets: Any, ceilings: Any, requested: Mapping[str, Any]) -> _Budgets:
        plan = _Budgets()
        base = contract_budgets if isinstance(contract_budgets, dict) else {}
        ws = ceilings if isinstance(ceilings, dict) else {}
        errors: list[dict[str, str]] = []
        for kind in requested:
            if kind not in BUDGET_KINDS:
                errors.append(
                    {
                        "field": f"budgets.{kind}"[:100],
                        "code": "UNKNOWN_KIND",
                        "message": "Unknown budget kind.",
                    }
                )
        if errors:
            raise RunError("VALIDATION_FAILED", "The budgets are not valid.", field_errors=errors)
        currency = base.get("currency")
        for kind in sorted(BUDGET_KINDS):
            if kind not in base and kind not in requested:
                continue
            authorised = _decimal(ws.get(kind, base.get(kind)))
            wanted = _decimal(requested.get(kind, base.get(kind)))
            if wanted is None or wanted < 0 or authorised is None:
                raise RunError(
                    "VALIDATION_FAILED",
                    "The budgets are not valid.",
                    field_errors=[
                        {"field": f"budgets.{kind}", "code": "INVALID", "message": "Not a valid limit."}
                    ],
                )
            if wanted > authorised:
                raise RunError(
                    "BUDGET_CEILING_EXCEEDED",
                    "A requested budget is above the authorized ceiling.",
                    details={"kind": kind},
                )
            if kind == "COST" and not (isinstance(currency, str) and _CURRENCY.match(currency)):
                raise RunError(
                    "VALIDATION_FAILED",
                    "The contract revision defines no budget currency.",
                    field_errors=[
                        {"field": "budgets.COST", "code": "CURRENCY_MISSING", "message": "No currency."}
                    ],
                )
            plan.rows.append((kind, wanted, currency if kind == "COST" else None, authorised))
        return plan

    @staticmethod
    def _check_quota(
        conn: "psycopg.Connection[TupleRow]",
        tenant: UUID,
        max_concurrent: int | None,
        max_per_hour: int | None,
    ) -> None:
        # The settings row is locked by the caller, so concurrent admissions of one tenant serialize here.
        if max_concurrent is not None:
            running = conn.execute(
                "SELECT count(*) FROM runs WHERE tenant_id = %s AND terminal_at IS NULL", (tenant,)
            ).fetchone()
            if running is not None and running[0] >= max_concurrent:
                raise RunError(
                    "QUOTA_EXCEEDED",
                    "The concurrent run quota is reached.",
                    details={"quota": "max_concurrent_runs"},
                )
        if max_per_hour is not None:
            recent = conn.execute(
                "SELECT count(*) FROM runs WHERE tenant_id = %s AND created_at > now() - interval '1 hour'",
                (tenant,),
            ).fetchone()
            if recent is not None and recent[0] >= max_per_hour:
                raise RunError(
                    "QUOTA_EXCEEDED",
                    "The hourly run quota is reached.",
                    details={"quota": "max_runs_per_hour"},
                )

    @staticmethod
    def _precheck_payload(
        conn: "psycopg.Connection[TupleRow]",
        tenant: UUID,
        run_id: UUID,
        command: CommandType,
        payload: dict[str, Any],
    ) -> None:
        def invalid(path: str, code: str) -> RunError:
            return RunError(
                "VALIDATION_FAILED",
                "The command payload is not valid.",
                field_errors=[
                    {"field": f"payload.{path}", "code": code, "message": "Not found or not usable."}
                ],
            )

        if command is CommandType.REVOKE_CAPABILITY:
            found = conn.execute(
                "SELECT 1 FROM capabilities WHERE tenant_id = %s AND id = %s",
                (tenant, payload["capability_id"]),
            ).fetchone()
            if found is None:
                raise invalid("capability_id", "NOT_FOUND")
        elif command is CommandType.CLARIFY:
            found = conn.execute(
                "SELECT 1 FROM run_clarifications WHERE tenant_id = %s AND id = %s AND run_id = %s",
                (tenant, payload["clarification_id"], run_id),
            ).fetchone()
            if found is None:
                raise invalid("clarification_id", "NOT_FOUND")
            artifact = payload.get("answer_artifact_id")
            if (
                artifact is not None
                and conn.execute(
                    "SELECT 1 FROM artifacts WHERE tenant_id = %s AND id = %s", (tenant, artifact)
                ).fetchone()
                is None
            ):
                raise invalid("answer_artifact_id", "NOT_FOUND")
        elif command is CommandType.ADJUST_BUDGET:
            budget = conn.execute(
                "SELECT reserved, consumed, ceiling, currency FROM run_budgets"
                " WHERE tenant_id = %s AND run_id = %s AND kind = %s",
                (tenant, run_id, payload["kind"]),
            ).fetchone()
            if budget is None:
                raise invalid("kind", "NO_SUCH_BUDGET")
            new_limit = _decimal(payload["new_limit"])
            if new_limit is None or new_limit < 0:
                raise invalid("new_limit", "INVALID")
            if payload["kind"] == "COST" and payload.get("currency") not in (None, budget[3]):
                raise invalid("currency", "CURRENCY_MISMATCH")
            if new_limit < budget[0] + budget[1] or (budget[2] is not None and new_limit > budget[2]):
                raise RunError(
                    "BUDGET_CEILING_EXCEEDED",
                    "The new limit is outside the allowed range.",
                    details={"kind": payload["kind"]},
                )

    @staticmethod
    def _explain_rejection(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, run_id: UUID, expected: int | None
    ) -> None:
        row = conn.execute(
            "SELECT status, control_revision FROM runs WHERE tenant_id = %s AND id = %s", (tenant, run_id)
        ).fetchone()
        if row is None:
            raise RunError("NOT_FOUND", "The run was not found.")
        if row[0] in TERMINAL_STATUSES:
            raise RunError("RUN_TERMINAL", "The run is already in a terminal state.")
        raise RunError(
            "REVISION_CONFLICT",
            "The run changed. Read it again and retry.",
            details={"current_control_revision": int(row[1]), "expected_control_revision": expected},
        )

    @staticmethod
    def _event(
        conn: "psycopg.Connection[TupleRow]",
        tenant: UUID,
        run_id: UUID,
        sequence: int,
        type_: str,
        control_revision: int,
        data: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO run_events (tenant_id, run_id, sequence, event_id, type, control_revision, data)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (tenant, run_id, sequence, uuid.uuid4(), type_, control_revision, Jsonb(data)),
        )

    @staticmethod
    def _audit(
        conn: "psycopg.Connection[TupleRow]",
        caller: Caller,
        event_type: str,
        run_id: UUID,
        rule_ids: list[str],
        data: dict[str, Any],
    ) -> None:
        kind = conn.execute(
            "SELECT kind FROM principals WHERE tenant_id = %s AND id = %s",
            (caller.tenant_id, caller.principal_id),
        ).fetchone()
        conn.execute(
            "INSERT INTO audit_events (tenant_id, id, run_id, event_type, actor_kind, actor_principal_id,"
            " decision,"
            " rule_ids, request_id, data) VALUES (%s,%s,%s,%s,%s,%s,'ALLOW',%s,%s,%s)",
            (
                caller.tenant_id,
                uuid.uuid4(),
                run_id,
                event_type,
                kind[0] if kind else "HUMAN",
                caller.principal_id,
                rule_ids,
                caller.request_id,
                Jsonb(data),
            ),
        )

    @staticmethod
    def _reconcile(
        conn: "psycopg.Connection[TupleRow]",
        tenant: UUID,
        subject_type: str,
        subject_id: UUID,
        run_id: UUID,
        seconds: int,
    ) -> None:
        conn.execute(
            "INSERT INTO reconcile_queue (tenant_id, id, subject_type, subject_id, run_id, due_at)"
            " VALUES (%s,%s,%s,%s,%s, now() + make_interval(secs => %s))",
            (tenant, uuid.uuid4(), subject_type, subject_id, run_id, seconds),
        )

    @staticmethod
    def _notify(conn: "psycopg.Connection[TupleRow]", tenant: UUID, run_id: UUID) -> None:
        """Wake-up hint for open streams. Delivered at commit. Correctness never depends on it (API-S-04)."""
        conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, f"{tenant}:{run_id}"))
