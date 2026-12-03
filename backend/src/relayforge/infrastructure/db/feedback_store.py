"""Feedback: submit, list and review (API-080..082, DATA-T51).

Feedback is the only free text the API accepts that can later become evaluation data, so it fails closed. The
API screens the text for personal identifiers and secrets (application/feedback/screen.py) and refuses a hit
without storing or echoing it. A stored annotation is `sanitized = false` until a reviewer accepts it.
Acceptance needs a different principal than the submitter and may carry a cleaner text, which is screened
too. Only an accepted, sanitized annotation is eligible as evaluation data (the table forbids ACCEPTED
without `sanitized`).
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.feedback.screen import ScreenResult, screen
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
    write_audit,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

COLUMNS = (
    "id, run_id, action_id, kind, annotation, sanitized, review_state, reviewed_by, reviewed_at,"
    " submitted_by, created_at, updated_at, revision"
)
SCREEN_VERSION = "deterministic-v1"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _feedback(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "run_id": str(row[1]) if row[1] else None,
        "action_id": str(row[2]) if row[2] else None,
        "kind": row[3],
        "annotation": row[4],
        "sanitized": bool(row[5]),
        "review_state": row[6],
        "reviewed_by": str(row[7]) if row[7] else None,
        "reviewed_at": _iso(row[8]),
        "submitted_by": str(row[9]),
        "created_at": _iso(row[10]),
        "updated_at": _iso(row[11]),
        "revision": int(row[12]),
    }


def blocked(result: ScreenResult) -> StoreError:
    """The refusal names categories and counts, never the text."""
    return StoreError(
        "PRIVACY_BLOCKED",
        "The text holds a personal identifier or a secret. Remove it and send the feedback again.",
        details={"categories": result.findings},
    )


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The feedback is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


class FeedbackStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_feedback(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None, review_state: str | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        tenant = caller.tenant_id
        where = ["tenant_id = %s"]
        params: list[Any] = [tenant]
        if review_state is not None:
            where.append("review_state = %s")
            params.append(review_state)
        if after is not None:
            where.append("(created_at, id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "feedback:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            rows = conn.execute(
                f"SELECT {COLUMNS} FROM feedback WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY created_at DESC, id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [_feedback(r) for r in page], ((page[-1][10], page[-1][0]) if len(rows) > limit else None)

    def record_block(self, caller: Caller, event: str, result: ScreenResult) -> None:
        """A refused text leaves an audit row with the categories, committed even though the request fails."""
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            write_audit(
                conn,
                caller,
                event,
                decision="DENY",
                rule_ids=["feedback.screen"],
                reason_code="PRIVACY_BLOCKED",
                data={"categories": result.findings, "screen": SCREEN_VERSION},
            )

    def submit(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            run_id, action_id = body.get("run_id"), body.get("action_id")
            if action_id is not None:
                action = conn.execute(
                    "SELECT run_id FROM action_proposals WHERE tenant_id = %s AND id = %s",
                    (tenant, action_id),
                ).fetchone()
                if action is None:
                    raise _invalid("action_id", "NOT_FOUND", "No action with this ID in the workspace.")
                if run_id is not None and str(action[0]) != str(run_id):
                    raise _invalid("action_id", "RUN_MISMATCH", "The action belongs to another run.")
                run_id = str(action[0])
            elif (
                run_id is not None
                and conn.execute(
                    "SELECT 1 FROM runs WHERE tenant_id = %s AND id = %s", (tenant, run_id)
                ).fetchone()
                is None
            ):
                raise _invalid("run_id", "NOT_FOUND", "No run with this ID in the workspace.")
            feedback_id = uuid4()
            conn.execute(
                "INSERT INTO feedback (tenant_id, id, run_id, action_id, kind, annotation, sanitized,"
                " review_state, submitted_by, provenance) VALUES (%s,%s,%s,%s,%s,%s,false,'PENDING',%s,%s)",
                (
                    tenant,
                    feedback_id,
                    run_id,
                    action_id,
                    body["kind"],
                    body["annotation"],
                    caller.principal_id,
                    Jsonb({"submitted_via": "api", "screen": SCREEN_VERSION}),
                ),
            )
            row = conn.execute(
                f"SELECT {COLUMNS} FROM feedback WHERE tenant_id = %s AND id = %s",  # noqa: S608
                (tenant, feedback_id),
            ).fetchone()
            assert row is not None  # noqa: S101
            return Done(
                201,
                _feedback(row),
                "feedback",
                feedback_id,
                {"kind": body["kind"], "length": len(body["annotation"]), "has_run": run_id is not None},
            )

        result = screen(body["annotation"])
        if result.blocked:
            self.record_block(caller, "feedback.submitted.blocked", result)
            raise blocked(result)
        return self._mutations.run(
            caller,
            permission="feedback:write",
            event="feedback.submitted",
            operation="POST /v1/feedback",
            key=key,
            request=body,
            work=work,
        )

    def review(
        self, caller: Caller, feedback_id: UUID, key: str, if_match: int, body: dict[str, Any]
    ) -> Outcome:
        clean = body.get("sanitized_annotation")

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            row = conn.execute(
                "SELECT review_state, revision, submitted_by FROM feedback WHERE tenant_id = %s AND id = %s"
                " FOR UPDATE",
                (tenant, feedback_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The feedback was not found.")
            if int(row[1]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The feedback changed. Read it again.",
                    details={"current_revision": int(row[1])},
                )
            if row[0] != "PENDING":
                raise StoreError("STATE_CONFLICT", "The feedback was reviewed already.")
            if row[2] == caller.principal_id:
                raise StoreError("SELF_APPROVAL_FORBIDDEN", "The submitter cannot review their own feedback.")
            accept = body["decision"] == "ACCEPT"
            if clean is not None and not accept:
                raise _invalid(
                    "sanitized_annotation", "NOT_ACCEPTED", "A clean text goes with an acceptance only."
                )
            conn.execute(
                "UPDATE feedback SET review_state = %s, sanitized = %s,"
                " annotation = COALESCE(%s, annotation), reviewed_by = %s, reviewed_at = now(),"
                " updated_at = now(), revision = revision + 1"
                " WHERE tenant_id = %s AND id = %s",
                (
                    "ACCEPTED" if accept else "REJECTED",
                    accept,
                    clean,
                    caller.principal_id,
                    tenant,
                    feedback_id,
                ),
            )
            fresh = conn.execute(
                f"SELECT {COLUMNS} FROM feedback WHERE tenant_id = %s AND id = %s",  # noqa: S608
                (tenant, feedback_id),
            ).fetchone()
            assert fresh is not None  # noqa: S101
            return Done(
                200,
                _feedback(fresh),
                "feedback",
                feedback_id,
                {"decision": body["decision"], "reason": body["reason"], "replaced_text": clean is not None},
            )

        if clean is not None:
            result = screen(clean)
            if result.blocked:
                self.record_block(caller, "feedback.reviewed.blocked", result)
                raise blocked(result)
        return self._mutations.run(
            caller,
            permission="feedback:review",
            event="feedback.reviewed",
            operation=f"POST /v1/feedback/{feedback_id}/review",
            key=key,
            request={**body, "if_match": if_match},
            work=work,
            resource_id=feedback_id,
        )
