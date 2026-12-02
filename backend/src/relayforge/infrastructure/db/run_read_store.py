"""Run reads and the reconciliation request: actions, Context Inspector, reconcile (API-046, 047, 055).

Reads check the named permission first (default deny, a grant may name one run), then read inside the
tenant, so a run of another tenant reads as 404 (INV-18). The Context Inspector returns the metadata that
the context engine and the planner stored in `context_envelopes` and `model_calls`: counts, hashes,
references, reasons, counters and token usage. It never returns prompt text, a fact value or a retrieval
query, and a usage figure the provider did not report is UNKNOWN, never zero (CTX-24).
"""

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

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

Conn = "psycopg.Connection[TupleRow]"
MAX_ENVELOPES = 100
MAX_CALLS_PER_ENVELOPE = 20
SECTION_KINDS = ("TRUSTED_INSTRUCTIONS", "TASK_STATE", "TOOL_SCHEMAS", "EVIDENCE", "HISTORY")
CLASSES = frozenset({"PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"})
ACTION_STATUSES = frozenset(
    {
        "PROPOSED",
        "VALIDATED",
        "DENIED",
        "AWAITING_APPROVAL",
        "AUTHORIZED",
        "INTENT_RECORDED",
        "DISPATCHING",
        "OUTCOME_UNKNOWN",
        "VERIFIED_SUCCESS",
        "VERIFIED_NO_EFFECT",
        "FAILED",
        "CANCELLED",
    }
)
ACTION_COLUMNS = (
    "p.id, p.run_id, p.step_id, c.id, c.capability_key, c.capability_version, p.effect_class, p.status,"
    " p.status_reason, p.resolution_basis, p.risk_class, p.desired_outcome,"
    " COALESCE(c.descriptor ->> 'destination', c.capability_key), p.canonical_hash, p.revision, p.created_at,"
    " p.updated_at"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _decimal(value: Any) -> str | None:
    if value is None:
        return None
    text = format(Decimal(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _count(value: Any, state: str) -> dict[str, Any]:
    """`value` is null if and only if the state is UNKNOWN."""
    if state == "UNKNOWN" or value is None:
        return {"value": None, "state": "UNKNOWN"}
    return {"value": int(value), "state": state}


def _int(value: Any, default: int = 0) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default


def _counters(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(k)[:100]: int(v)
        for k, v in sorted(value.items())
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0
    }


def _sections(composition: Any) -> list[dict[str, Any]]:
    sections = composition.get("sections") if isinstance(composition, Mapping) else None
    if not isinstance(sections, Mapping):
        return []
    out = []
    for kind in SECTION_KINDS:
        body = sections.get(kind)
        if isinstance(body, Mapping):
            items = body.get("items")
            out.append(
                {
                    "kind": kind,
                    "item_count": len(items) if isinstance(items, list) else _int(items),
                    "estimated_tokens": _int(body.get("estimated_tokens")),
                }
            )
    return out


def _budget(composition: Any) -> dict[str, Any] | None:
    ledger = composition.get("budget_ledger") if isinstance(composition, Mapping) else None
    if not isinstance(ledger, Mapping):
        return None
    return {
        "context_limit": _int(ledger.get("context_limit")),
        "output_reserve": _int(ledger.get("output_reserve")),
        "safety_margin": _int(ledger.get("safety_margin")),
        "working_input_limit": _int(ledger.get("working_input_limit")),
        "granted": dict(list(_counters(ledger.get("granted")).items())[:20]),
    }


def _facts(value: Any) -> list[dict[str, Any]]:
    out = []
    for fact in value if isinstance(value, list) else []:
        if isinstance(fact, Mapping) and fact.get("entity_id") and _int(fact.get("revision_no")) >= 1:
            ref = fact.get("provenance_ref")
            out.append(
                {
                    "entity_id": str(fact["entity_id"]),
                    "revision_no": int(fact["revision_no"]),
                    "provenance_ref": str(ref)[:200] if ref is not None else None,
                }
            )
    return out[:1000]


def _notes(value: Any, invalidated: bool, reason: str | None) -> list[dict[str, Any]]:
    """Compaction and retrieval decisions as counts and reasons. A retrieval query text is never returned."""
    out: list[dict[str, Any]] = []
    for note in value if isinstance(value, list) else []:
        if not isinstance(note, Mapping):
            continue
        if note.get("kind") == "compaction":
            parts = []
            if "shown" in note and "total" in note:
                parts.append(f"shown {_int(note['shown'])} of {_int(note['total'])}")
            if isinstance(note.get("refs"), list):
                parts.append(f"{len(note['refs'])} references dropped")
            if note.get("reason"):
                parts.append(f"reason {str(note['reason'])[:80]}")
            out.append(
                {
                    "kind": "COMPACTION",
                    "code": str(note.get("action") or "compaction")[:100],
                    "detail": "; ".join(parts)[:300] or None,
                }
            )
        elif note.get("kind") == "retrieval":
            out.append(
                {
                    "kind": "RETRIEVAL",
                    "code": str(note.get("method") or "retrieval")[:100],
                    "detail": (
                        f"result {str(note.get('result') or 'unknown')[:40]};"
                        f" shown {_int(note.get('shown'))} of {_int(note.get('total'))}"
                    )[:300],
                }
            )
    if invalidated:
        out.append({"kind": "INVALIDATION", "code": (reason or "INVALIDATED")[:100], "detail": None})
    return out[:100]


def _dependencies(vector: Any) -> list[dict[str, Any]]:
    entries = vector.get("entries") if isinstance(vector, Mapping) else None
    out = []
    for e in entries if isinstance(entries, list) else []:
        if isinstance(e, Mapping) and e.get("dep_type") and e.get("dep_id") is not None:
            out.append(
                {
                    "dep_type": str(e["dep_type"])[:50],
                    "dep_id": str(e["dep_id"])[:100],
                    "revision_no": _int(e.get("revision_no")),
                }
            )
    return out[:1000]


def _model_call(row: tuple[Any, ...]) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "input_tokens": _count(row[6], row[7]),
        "output_tokens": _count(row[8], row[9]),
        "cost": {
            "amount": _decimal(row[12]) if row[14] != "UNKNOWN" else None,
            "currency": row[13] if row[14] != "UNKNOWN" else None,
            "state": row[14],
        },
        "latency_ms": int(row[15]) if row[15] is not None else None,
    }
    if row[10] is not None:
        usage["cached_tokens"] = _count(row[10], "ACTUAL")
    if row[11] is not None:
        usage["reasoning_tokens"] = _count(row[11], "ACTUAL")
    return {
        "id": str(row[0]),
        "model_profile_id": str(row[2]),
        "outcome": row[3],
        "failure_code": row[4],
        "reserved_tokens": int(row[5]),
        "usage": usage,
        "started_at": _iso(row[16]),
        "finished_at": _iso(row[17]),
    }


def _envelope(row: tuple[Any, ...], calls: list[dict[str, Any]]) -> dict[str, Any]:
    composition = row[5]
    destination = composition.get("destination_class") if isinstance(composition, Mapping) else None
    estimator = composition.get("estimator") if isinstance(composition, Mapping) else None
    return {
        "envelope_id": str(row[0]),
        "step_id": str(row[1]) if row[1] else None,
        "plan_revision_no": int(row[2]),
        "envelope_hash": bytes(row[3]).hex(),
        "dependency_vector_hash": bytes(row[4]).hex(),
        "composition": _sections(composition),
        "fact_revisions": _facts(row[6]),
        "selected_capability_ids": [str(c) for c in row[7]][:200] if isinstance(row[7], list) else [],
        "notes": _notes(row[8], row[13] is not None, row[14]),
        "token_budget": int(row[9]),
        "estimated_input_tokens": int(row[10]),
        "input_tokens": _count(row[11], row[12]),
        "invalidated_at": _iso(row[13]),
        "invalidation_reason": row[14][:200] if row[14] else None,
        "dependency_revisions": _dependencies(row[16]),
        "budget": _budget(composition),
        "sanitization": dict(list(_counters(composition.get("sanitization")).items())[:100])
        if isinstance(composition, Mapping)
        else {},
        "destination_class": destination if destination in CLASSES else None,
        "estimator": str(estimator)[:64] if estimator else None,
        "model_calls": calls[:MAX_CALLS_PER_ENVELOPE],
        "created_at": _iso(row[15]),
    }


class RunReadStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    @staticmethod
    def _readable_run(conn: Any, caller: Caller, run_id: UUID, permission: str) -> None:
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission, run_id):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
        if (
            conn.execute(
                "SELECT 1 FROM runs WHERE tenant_id = %s AND id = %s", (caller.tenant_id, run_id)
            ).fetchone()
            is None
        ):
            raise StoreError("NOT_FOUND", "The run was not found.")

    # ---- API-046 ----------------------------------------------------------------------------------------
    def list_actions(
        self,
        caller: Caller,
        run_id: UUID,
        limit: int,
        after: tuple[datetime, UUID] | None,
        status: str | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        tenant = caller.tenant_id
        where = ["p.tenant_id = %s", "p.run_id = %s"]
        params: list[Any] = [tenant, run_id]
        if status is not None:
            where.append("p.status = %s")
            params.append(status)
        if after is not None:
            where.append("(p.created_at, p.id) > (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            self._readable_run(conn, caller, run_id, "run:read")
            rows = conn.execute(
                f"SELECT {ACTION_COLUMNS} FROM action_proposals p"  # noqa: S608
                " JOIN capabilities c ON c.tenant_id = p.tenant_id AND c.id = p.capability_id"
                f" WHERE {' AND '.join(where)} ORDER BY p.created_at, p.id LIMIT %s",
                params,
            ).fetchall()
            page = rows[:limit]
            ids = [r[0] for r in page]
            attempts = conn.execute(
                "SELECT action_id, attempt_no, state, started_at, finished_at, error_code, retryable"
                " FROM action_attempts WHERE tenant_id = %s AND action_id = ANY(%s) ORDER BY attempt_no",
                (tenant, ids),
            ).fetchall()
            receipts = conn.execute(
                "SELECT DISTINCT ON (action_id) action_id, external_reference, verification_state,"
                " verified_at, attested_by FROM receipts WHERE tenant_id = %s AND action_id = ANY(%s)"
                " ORDER BY action_id, created_at DESC, id DESC",
                (tenant, ids),
            ).fetchall()
            bound = conn.execute(
                "SELECT DISTINCT ON (action_id) action_id, bound_resources FROM approvals"
                " WHERE tenant_id = %s AND action_id = ANY(%s) ORDER BY action_id, created_at DESC, id DESC",
                (tenant, ids),
            ).fetchall()
        tries: dict[UUID, list[dict[str, Any]]] = {}
        for a in attempts:
            tries.setdefault(a[0], []).append(
                {
                    "attempt_no": int(a[1]),
                    "state": a[2],
                    "started_at": _iso(a[3]),
                    "finished_at": _iso(a[4]),
                    "error_code": a[5],
                    "retryable": a[6],
                }
            )
        receipt = {
            r[0]: {
                "external_reference": r[1],
                "verification_state": r[2],
                "verified_at": _iso(r[3]),
                "attested": r[4] is not None,
            }
            for r in receipts
        }
        resources = {
            b[0]: [
                {"entity_id": str(x["entity_id"]), "revision_no": int(x["revision_no"])}
                for x in (b[1] if isinstance(b[1], list) else [])
                if isinstance(x, Mapping) and x.get("entity_id") and x.get("revision_no") is not None
            ]
            for b in bound
        }
        items = [
            {
                "id": str(r[0]),
                "run_id": str(r[1]),
                "step_id": str(r[2]),
                "capability": {"id": str(r[3]), "key": r[4], "version": int(r[5])},
                "effect_class": r[6],
                "status": r[7],
                "status_reason": r[8],
                "resolution_basis": r[9],
                "risk_class": r[10],
                "desired_outcome": r[11],
                "destination": r[12],
                "canonical_hash": bytes(r[13]).hex(),
                "resource_versions": resources.get(r[0], []),
                "attempts": tries.get(r[0], []),
                "receipt": receipt.get(r[0]),
                "revision": int(r[14]),
                "created_at": _iso(r[15]),
                "updated_at": _iso(r[16]),
            }
            for r in page
        ]
        return items, ((page[-1][15], page[-1][0]) if len(rows) > limit else None)

    # ---- API-047 ----------------------------------------------------------------------------------------
    def run_context(self, caller: Caller, run_id: UUID, step_id: UUID | None) -> dict[str, Any]:
        tenant = caller.tenant_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            self._readable_run(conn, caller, run_id, "run:read")
            where = ["e.tenant_id = %s", "e.run_id = %s"]
            params: list[Any] = [tenant, run_id]
            if step_id is not None:
                if (
                    conn.execute(
                        "SELECT 1 FROM steps WHERE tenant_id = %s AND run_id = %s AND id = %s",
                        (tenant, run_id, step_id),
                    ).fetchone()
                    is None
                ):
                    raise StoreError("NOT_FOUND", "The step was not found.")
                where.append("e.step_id = %s")
                params.append(step_id)
            params.append(MAX_ENVELOPES)
            rows = conn.execute(
                "SELECT e.id, e.step_id, e.plan_revision_no, e.envelope_hash, e.dependency_vector_hash,"  # noqa: S608
                " e.composition, e.fact_revisions, e.selected_capability_ids, e.notes, e.token_budget,"
                " e.estimated_input_tokens, e.input_tokens, e.input_tokens_state, e.invalidated_at,"
                " e.invalidation_reason, e.created_at, e.dependency_vector FROM context_envelopes e"
                f" WHERE {' AND '.join(where)} ORDER BY e.created_at DESC, e.id DESC LIMIT %s",
                params,
            ).fetchall()
            calls = conn.execute(
                "SELECT id, context_envelope_id, model_profile_id, outcome, failure_code, reserved_tokens,"
                " input_tokens, input_tokens_state, output_tokens, output_tokens_state, cached_tokens,"
                " reasoning_tokens, cost_amount, cost_currency, cost_state, latency_ms, started_at,"
                " finished_at FROM model_calls WHERE tenant_id = %s AND run_id = %s"
                " AND context_envelope_id = ANY(%s)"
                " ORDER BY started_at, id",
                (tenant, run_id, [r[0] for r in rows]),
            ).fetchall()
        by_envelope: dict[UUID, list[dict[str, Any]]] = {}
        for c in calls:
            by_envelope.setdefault(c[1], []).append(_model_call(c))
        return {
            "run_id": str(run_id),
            "step_id": str(step_id) if step_id else None,
            "envelopes": [_envelope(r, by_envelope.get(r[0], [])) for r in rows],
        }

    # ---- API-055 ----------------------------------------------------------------------------------------
    def request_reconciliation(
        self, caller: Caller, action_id: UUID, key: str, if_match: int, body: dict[str, Any]
    ) -> Outcome:
        resolution = body["resolution"]
        evidence = body.get("evidence_refs") or []

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            row = conn.execute(
                "SELECT run_id, status, revision FROM action_proposals WHERE tenant_id = %s AND id = %s",
                (tenant, action_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The action was not found.")
            run_id, status, revision = row
            if int(revision) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The action changed. Read it again.",
                    details={"current_revision": int(revision)},
                )
            if status != "OUTCOME_UNKNOWN":
                raise StoreError(
                    "RECONCILIATION_NOT_ALLOWED",
                    "Only an action whose outcome is unknown can be reconciled.",
                    details={"status": status},
                )
            if resolution in ("CONFIRM_SUCCESS", "CONFIRM_NO_EFFECT") and not evidence:
                raise StoreError(
                    "RECONCILIATION_NOT_ALLOWED",
                    "A confirmation needs evidence. It cannot force an outcome without it.",
                )
            if evidence:
                ids = sorted({str(e["artifact_id"]) for e in evidence})
                found = conn.execute(
                    "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND id = ANY(%s::uuid[])"
                    " AND state = 'ACTIVE'",
                    (tenant, ids),
                ).fetchone()
                if found is None or int(found[0]) != len(ids):
                    raise StoreError(
                        "VALIDATION_FAILED",
                        "The evidence is not valid.",
                        field_errors=[
                            {
                                "field": "evidence_refs",
                                "code": "NOT_FOUND",
                                "message": "An evidence artifact is not in the workspace.",
                            }
                        ],
                    )
            if resolution != "VERIFY_NOW":
                involved = conn.execute(
                    "SELECT (SELECT requested_by FROM runs WHERE tenant_id = %s AND id = %s) = %s"
                    " OR EXISTS (SELECT 1 FROM approvals WHERE tenant_id = %s AND action_id = %s"
                    " AND maker_principal_id = %s)",
                    (tenant, run_id, caller.principal_id, tenant, action_id, caller.principal_id),
                ).fetchone()
                if involved is not None and involved[0]:
                    raise StoreError(
                        "SELF_ATTESTATION_FORBIDDEN",
                        "The requester of the run or the maker of the approval cannot attest its outcome.",
                    )
            open_request = conn.execute(
                "SELECT 1 FROM reconciliations WHERE tenant_id = %s AND action_id = %s"
                " AND state IN ('PERSISTED', 'DELIVERED')",
                (tenant, action_id),
            ).fetchone()
            if open_request is not None:
                raise StoreError("STATE_CONFLICT", "A reconciliation request for this action is still open.")
            number = conn.execute(
                "SELECT COALESCE(max(request_no), 0) + 1 FROM reconciliations WHERE tenant_id = %s"
                " AND action_id = %s",
                (tenant, action_id),
            ).fetchone()
            assert number is not None  # noqa: S101
            request_no = int(number[0])
            request_hash = hashlib.sha256(
                json.dumps({"action": str(action_id), **body}, sort_keys=True, separators=(",", ":")).encode()
            ).digest()
            rec_id = uuid4()
            try:
                with conn.transaction():  # a concurrent request for the same number loses on the unique key
                    created = conn.execute(
                        "INSERT INTO reconciliations (tenant_id, id, action_id, run_id, request_no,"
                        " resolution, state, reason, evidence_refs, requested_by, request_hash)"
                        " VALUES (%s,%s,%s,%s,%s,%s,'PERSISTED',%s,%s,%s,%s) RETURNING created_at",
                        (
                            tenant,
                            rec_id,
                            action_id,
                            run_id,
                            request_no,
                            resolution,
                            body["reason"],
                            Jsonb(evidence),
                            caller.principal_id,
                            request_hash,
                        ),
                    ).fetchone()
            except pgerr.UniqueViolation as exc:
                raise StoreError(
                    "STATE_CONFLICT", "A reconciliation request for this action is still open."
                ) from exc
            assert created is not None  # noqa: S101
            # The relay starts ActionReconciliationWorkflow from this row (REC-03). One workflow per request.
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, run_id, kind, workflow_id, subject_type, subject_id,"
                " ref_id, payload, state)"
                " VALUES (%s,%s,%s,'START_RECONCILIATION',%s,'ACTION',%s,%s,%s,'PENDING')",
                (
                    tenant,
                    uuid4(),
                    run_id,
                    f"recon:{tenant}:{action_id}:{request_no}",
                    action_id,
                    rec_id,
                    Jsonb({}),
                ),
            )
            return Done(
                202,
                {
                    "id": str(rec_id),
                    "action_id": str(action_id),
                    "resolution": resolution,
                    "resolution_basis": None,
                    "state": "PERSISTED",
                    "created_at": _iso(created[0]),
                },
                "reconciliation",
                rec_id,
                {
                    "action_id": str(action_id),
                    "run_id": str(run_id),
                    "resolution": resolution,
                    "request_no": request_no,
                    "evidence_count": len(evidence),
                },
            )

        return self._mutations.run(
            caller,
            permission="action:reconcile",
            event="reconciliation.requested",
            operation=f"POST /v1/actions/{action_id}/reconcile",
            key=key,
            request={**body, "if_match": if_match},
            work=work,
            resource_id=action_id,
        )
