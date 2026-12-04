"""Contracts, drafts, revisions, diff and publication on PostgreSQL (API-020..API-028, DATA-T13..T15).

Every method runs in one explicit transaction with the tenant set first (DATA-RLS-03). Mutations go through
`Mutator`: permission, idempotency key, work, audit. A published revision is immutable (trigger
`contract_revisions_guard`), so a published contract gets its next revision only through a new DRAFT.

rf_api holds no DELETE on `contract_revision_capabilities`. A draft therefore can gain capabilities but
not lose them, and a PUT that removes one answers 501 NOT_IMPLEMENTED until the grant exists (see ADR-27).
"""

import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from jsonschema import Draft202012Validator
from jsonschema import SchemaError as JsonSchemaError
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.shadow.plan import (
    MIXED_MODE,
    PlanInvalid,
    is_deterministic,
    mixed_mode_reason,
    parse_plan,
    unapproved_exact_fields,
)
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import RevisionConflict, compare_and_set, tenant_transaction

Conn = "psycopg.Connection[TupleRow]"
CONTENT_FIELDS = (
    "input_schema",
    "output_schema",
    "business_assertions",
    "budgets",
    "default_mode",
    "approval_policy",
    "evaluation_requirements",
    "step_graph",
)
REFERENCE_FIELDS = (
    ("prompt_version_id", "prompt_versions"),
    ("model_profile_id", "model_profiles"),
    ("policy_version_id", "policy_versions"),
    ("privacy_version_id", "privacy_versions"),
)
USABLE_CAPABILITY_STATES = ("VALIDATED", "SHADOW_READY")
HARD_CODES = frozenset({"REFERENCE_NOT_FOUND", "CAPABILITY_NOT_FOUND"})
MAX_DIFF_CHANGES = 1000
MAX_ISSUES = 200

REVISION_COLUMNS = (
    "r.id, r.contract_id, r.revision_no, r.state, r.input_schema, r.output_schema, r.business_assertions,"
    " r.budgets, r.default_mode, r.approval_policy, r.evaluation_requirements, r.step_graph,"
    " r.prompt_version_id, r.model_profile_id, r.policy_version_id, r.privacy_version_id, r.content_hash,"
    " r.published_at, r.published_by, r.created_at, r.updated_at, r.revision,"
    " coalesce((SELECT array_agg(k.capability_id ORDER BY k.capability_id)"
    " FROM contract_revision_capabilities k WHERE k.tenant_id = r.tenant_id"
    " AND k.contract_revision_id = r.id),"
    " '{}')"
)
CONTRACT_COLUMNS = (
    "c.id, c.name, c.latest_published_revision_id,"
    " (SELECT d.id FROM contract_revisions d WHERE d.tenant_id = c.tenant_id AND d.contract_id = c.id"
    " AND d.state = 'DRAFT' ORDER BY d.revision_no DESC LIMIT 1),"
    " c.created_by, c.created_at, c.updated_at, c.revision"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def content_hash(doc: Mapping[str, Any]) -> str:
    """SHA-256 over the canonical JSON of the content of a revision (not its identity or revision number)."""
    content = {name: doc[name] for name in CONTENT_FIELDS}
    content["capability_ids"] = sorted(str(c) for c in doc["capability_ids"])
    for field, _ in REFERENCE_FIELDS:
        content[field] = str(doc[field])
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(b"relayforge.contract.v1\x00" + canonical.encode()).hexdigest()


def _doc_of(row: tuple[Any, ...]) -> dict[str, Any]:
    """The content of a revision row as plain JSON values."""
    return {
        "input_schema": row[4],
        "output_schema": row[5],
        "business_assertions": row[6],
        "budgets": row[7],
        "default_mode": row[8],
        "approval_policy": row[9],
        "evaluation_requirements": row[10],
        "step_graph": row[11],
        "prompt_version_id": str(row[12]),
        "model_profile_id": str(row[13]),
        "policy_version_id": str(row[14]),
        "privacy_version_id": str(row[15]),
        "capability_ids": sorted(str(c) for c in row[22]),
    }


class ContractStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    # ---- reads ------------------------------------------------------------------------------------------
    def list_contracts(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        text: str | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["c.tenant_id = %s"]
        params: list[Any] = [caller.tenant_id]
        if text:
            where.append("c.name ILIKE %s ESCAPE '\\'")
            params.append("%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if after is not None:
            where.append("(c.created_at, c.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "contract:read")
            rows = conn.execute(
                f"SELECT {CONTRACT_COLUMNS} FROM contracts c WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY c.created_at DESC, c.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [self._contract(r) for r in page], ((page[-1][5], page[-1][0]) if len(rows) > limit else None)

    def get_contract(self, caller: Caller, contract_id: UUID) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "contract:read", contract_id)
            return self._load_contract(conn, caller.tenant_id, contract_id)

    def list_revisions(
        self, caller: Caller, contract_id: UUID, limit: int, before_no: int | None
    ) -> tuple[list[dict[str, Any]], int | None]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "contract:read", contract_id)
            self._load_contract(conn, caller.tenant_id, contract_id)
            rows = conn.execute(
                f"SELECT {REVISION_COLUMNS} FROM contract_revisions r"  # noqa: S608
                " WHERE r.tenant_id = %s AND r.contract_id = %s AND (%s::int IS NULL OR r.revision_no < %s)"
                " ORDER BY r.revision_no DESC LIMIT %s",
                (caller.tenant_id, contract_id, before_no, before_no, limit + 1),
            ).fetchall()
        page = rows[:limit]
        return [self._summary(r) for r in page], (int(page[-1][2]) if len(rows) > limit else None)

    def get_revision(self, caller: Caller, contract_id: UUID, revision_id: UUID) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "contract:read", contract_id)
            return self._load_revision(conn, caller.tenant_id, contract_id, revision_id)

    def diff(self, caller: Caller, contract_id: UUID, from_no: int, to_no: int) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "contract:read", contract_id)
            self._load_contract(conn, caller.tenant_id, contract_id)
            docs = []
            for number in (from_no, to_no):
                row = conn.execute(
                    f"SELECT {REVISION_COLUMNS} FROM contract_revisions r"  # noqa: S608
                    " WHERE r.tenant_id = %s AND r.contract_id = %s AND r.revision_no = %s",
                    (caller.tenant_id, contract_id, number),
                ).fetchone()
                if row is None:
                    raise StoreError("NOT_FOUND", "The contract revision was not found.")
                docs.append(_doc_of(row))
        changes: list[dict[str, Any]] = []
        _diff("", docs[0], docs[1], changes)
        if len(changes) > MAX_DIFF_CHANGES:
            raise StoreError("VALIDATION_FAILED", "The difference is too large to return.")
        return {"from_revision_no": from_no, "to_revision_no": to_no, "changes": changes}

    # ---- mutations --------------------------------------------------------------------------------------
    def create_contract(self, caller: Caller, key: str, name: str, draft: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            self._require_references(conn, caller.tenant_id, draft)
            contract_id, revision_id = uuid.uuid4(), uuid.uuid4()
            created = conn.execute(
                "INSERT INTO contracts (tenant_id, id, name, created_by) VALUES (%s,%s,%s,%s)"
                " ON CONFLICT (tenant_id, name) DO NOTHING RETURNING id",
                (caller.tenant_id, contract_id, name, caller.principal_id),
            ).fetchone()
            if created is None:
                raise StoreError("DUPLICATE_NAME", "A contract with this name already exists.")
            self._insert_revision(conn, caller, contract_id, revision_id, 1, draft)
            body = self._load_contract(conn, caller.tenant_id, contract_id)
            return Done(
                201,
                body,
                "contract",
                contract_id,
                {"contract_revision_id": str(revision_id), "revision_no": 1},
            )

        return self._mutations.run(
            caller,
            permission="contract:write",
            event="contract.created",
            operation="POST /v1/contracts",
            key=key,
            request={"name": name, "draft": draft},
            work=work,
        )

    def update_draft(
        self, caller: Caller, contract_id: UUID, key: str, if_match: int, draft: dict[str, Any]
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            self._load_contract(conn, caller.tenant_id, contract_id)
            row = conn.execute(
                "SELECT id, revision FROM contract_revisions WHERE tenant_id = %s AND contract_id = %s"
                " AND state = 'DRAFT' FOR UPDATE",
                (caller.tenant_id, contract_id),
            ).fetchone()
            if row is None:
                raise StoreError("STATE_CONFLICT", "The contract has no open draft. Start one first.")
            draft_id, current = row[0], int(row[1])
            if current != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The draft changed. Read it again.",
                    details={"current_revision": current},
                )
            self._require_references(conn, caller.tenant_id, draft)
            wanted = {UUID(c) for c in draft["capability_ids"]}
            have = {
                r[0]
                for r in conn.execute(
                    "SELECT capability_id FROM contract_revision_capabilities"
                    " WHERE tenant_id = %s AND contract_revision_id = %s",
                    (caller.tenant_id, draft_id),
                ).fetchall()
            }
            if have - wanted:
                raise StoreError(
                    "NOT_IMPLEMENTED",
                    "Removing a capability from a draft is not available yet.",
                    details={"reason": "database grant pending"},
                )
            assignments: dict[str, Any] = {
                name: Jsonb(draft[name]) for name in CONTENT_FIELDS if name != "default_mode"
            }
            assignments["default_mode"] = draft["default_mode"]
            for field, _ in REFERENCE_FIELDS:
                assignments[field] = draft[field]
            try:
                compare_and_set(conn, "contract_revisions", caller.tenant_id, draft_id, if_match, assignments)
            except RevisionConflict:
                raise StoreError("PRECONDITION_FAILED", "The draft changed. Read it again.") from None
            self._add_capabilities(conn, caller.tenant_id, draft_id, wanted - have)
            body = self._load_revision(conn, caller.tenant_id, contract_id, draft_id)
            return Done(200, body, "contract_revision", draft_id, {"revision_no": body["revision_no"]})

        return self._mutations.run(
            caller,
            permission="contract:write",
            event="contract.draft_updated",
            operation=f"PUT /v1/contracts/{contract_id}/draft",
            key=key,
            request={"draft": draft, "if_match": if_match},
            work=work,
            resource_id=contract_id,
        )

    def create_draft(
        self, caller: Caller, contract_id: UUID, key: str, if_match: int, base_revision_id: UUID | None
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            contract = conn.execute(
                "SELECT revision, latest_published_revision_id FROM contracts"
                " WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, contract_id),
            ).fetchone()
            if contract is None:
                raise StoreError("NOT_FOUND", "The contract was not found.")
            if int(contract[0]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The contract changed. Read it again.",
                    details={"current_revision": int(contract[0])},
                )
            if conn.execute(
                "SELECT 1 FROM contract_revisions WHERE tenant_id = %s AND contract_id = %s"
                " AND state = 'DRAFT'",
                (caller.tenant_id, contract_id),
            ).fetchone():
                raise StoreError("STATE_CONFLICT", "The contract already has an open draft.")
            base_id = base_revision_id or contract[1]
            if base_id is None:
                raise StoreError("STATE_CONFLICT", "The contract has no published revision to start from.")
            base = conn.execute(
                "SELECT id, state FROM contract_revisions WHERE tenant_id = %s AND contract_id = %s"
                " AND id = %s",
                (caller.tenant_id, contract_id, base_id),
            ).fetchone()
            if base is None:
                raise StoreError("NOT_FOUND", "The base revision was not found.")
            number = conn.execute(
                "SELECT max(revision_no) + 1 FROM contract_revisions"
                " WHERE tenant_id = %s AND contract_id = %s",
                (caller.tenant_id, contract_id),
            ).fetchone()
            assert number is not None  # noqa: S101
            draft_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO contract_revisions (tenant_id, id, contract_id, revision_no, state,"
                " input_schema,"
                " output_schema, business_assertions, budgets, default_mode, approval_policy,"
                " evaluation_requirements, step_graph, prompt_version_id, model_profile_id,"
                " policy_version_id,"
                " privacy_version_id)"
                " SELECT tenant_id, %s, contract_id, %s, 'DRAFT', input_schema, output_schema,"
                " business_assertions, budgets, default_mode, approval_policy, evaluation_requirements,"
                " step_graph, prompt_version_id, model_profile_id, policy_version_id, privacy_version_id"
                " FROM contract_revisions WHERE tenant_id = %s AND id = %s",
                (draft_id, number[0], caller.tenant_id, base_id),
            )
            conn.execute(
                "INSERT INTO contract_revision_capabilities (tenant_id, contract_revision_id, capability_id)"
                " SELECT tenant_id, %s, capability_id FROM contract_revision_capabilities"
                " WHERE tenant_id = %s AND contract_revision_id = %s",
                (draft_id, caller.tenant_id, base_id),
            )
            compare_and_set(conn, "contracts", caller.tenant_id, contract_id, if_match, {})
            body = self._load_revision(conn, caller.tenant_id, contract_id, draft_id)
            return Done(
                201,
                body,
                "contract_revision",
                draft_id,
                {"revision_no": body["revision_no"], "base_revision_id": str(base_id)},
            )

        return self._mutations.run(
            caller,
            permission="contract:write",
            event="contract.draft_created",
            operation=f"POST /v1/contracts/{contract_id}/draft",
            key=key,
            request={
                "base_revision_id": str(base_revision_id) if base_revision_id else None,
                "if_match": if_match,
            },
            work=work,
            resource_id=contract_id,
        )

    def publish(
        self, caller: Caller, contract_id: UUID, key: str, if_match: int, draft_id: UUID, expected_hash: str
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            contract = conn.execute(
                "SELECT revision FROM contracts WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, contract_id),
            ).fetchone()
            if contract is None:
                raise StoreError("NOT_FOUND", "The contract was not found.")
            row = conn.execute(
                f"SELECT {REVISION_COLUMNS} FROM contract_revisions r"  # noqa: S608
                " WHERE r.tenant_id = %s AND r.contract_id = %s AND r.id = %s FOR UPDATE",
                (caller.tenant_id, contract_id, draft_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The draft was not found.")
            if row[3] != "DRAFT":
                raise StoreError("STATE_CONFLICT", "The revision is already published.")
            if int(row[21]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The draft changed. Read it again.",
                    details={"current_revision": int(row[21])},
                )
            doc = _doc_of(row)
            digest = content_hash(doc)
            if digest != expected_hash:
                raise StoreError(
                    "REVISION_CONFLICT",
                    "The draft content differs from the content that was reviewed.",
                    details={"current_content_hash": digest},
                )
            issues = self._issues(conn, caller.tenant_id, doc)
            errors = [i for i in issues if i["severity"] == "ERROR"]
            if errors:
                raise StoreError(
                    "VALIDATION_FAILED",
                    "The draft does not pass validation.",
                    field_errors=[
                        {"field": i["path"], "code": i["code"], "message": i["message"]} for i in errors[:20]
                    ],
                )
            conn.execute(
                "UPDATE contract_revisions SET state = 'PUBLISHED', content_hash = %s, published_at = now(),"
                " published_by = %s, updated_at = now(), revision = revision + 1"
                " WHERE tenant_id = %s AND id = %s AND state = 'DRAFT'",
                (bytes.fromhex(digest), caller.principal_id, caller.tenant_id, draft_id),
            )
            compare_and_set(
                conn,
                "contracts",
                caller.tenant_id,
                contract_id,
                int(contract[0]),
                {"latest_published_revision_id": draft_id},
            )
            body = self._load_revision(conn, caller.tenant_id, contract_id, draft_id)
            return Done(
                201,
                body,
                "contract_revision",
                draft_id,
                {"revision_no": body["revision_no"], "content_hash": digest},
            )

        return self._mutations.run(
            caller,
            permission="contract:publish",
            event="contract.published",
            operation=f"POST /v1/contracts/{contract_id}/publish",
            key=key,
            request={
                "draft_revision_id": str(draft_id),
                "expected_content_hash": expected_hash,
                "if_match": if_match,
            },
            work=work,
            resource_id=contract_id,
        )

    # ---- helpers ----------------------------------------------------------------------------------------
    @staticmethod
    def _require(
        conn: "psycopg.Connection[TupleRow]", caller: Caller, permission: str, resource: UUID | None = None
    ) -> None:
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission, resource):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")

    @staticmethod
    def _contract(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": str(row[0]),
            "name": row[1],
            "latest_published_revision_id": str(row[2]) if row[2] else None,
            "draft_revision_id": str(row[3]) if row[3] else None,
            "created_by": str(row[4]),
            "created_at": _iso(row[5]),
            "updated_at": _iso(row[6]),
            "revision": int(row[7]),
        }

    def _load_contract(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, contract_id: UUID
    ) -> dict[str, Any]:
        row = conn.execute(
            f"SELECT {CONTRACT_COLUMNS} FROM contracts c WHERE c.tenant_id = %s AND c.id = %s",  # noqa: S608
            (tenant, contract_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The contract was not found.")
        return self._contract(row)

    @staticmethod
    def _digest(row: tuple[Any, ...]) -> str:
        return bytes(row[16]).hex() if row[16] is not None else content_hash(_doc_of(row))

    def _summary(self, row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": str(row[0]),
            "contract_id": str(row[1]),
            "revision_no": int(row[2]),
            "state": row[3],
            "content_hash": self._digest(row),
            "prompt_version_id": str(row[12]),
            "model_profile_id": str(row[13]),
            "policy_version_id": str(row[14]),
            "privacy_version_id": str(row[15]),
            "published_at": _iso(row[17]),
            "created_at": _iso(row[19]),
            "updated_at": _iso(row[20]),
            "revision": int(row[21]),
        }

    def _load_revision(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, contract_id: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        row = conn.execute(
            f"SELECT {REVISION_COLUMNS} FROM contract_revisions r"  # noqa: S608
            " WHERE r.tenant_id = %s AND r.contract_id = %s AND r.id = %s",
            (tenant, contract_id, revision_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The contract revision was not found.")
        doc = _doc_of(row)
        issues = self._issues(conn, tenant, doc) if row[3] == "DRAFT" else None
        return {
            "id": str(row[0]),
            "contract_id": str(row[1]),
            "revision_no": int(row[2]),
            "state": row[3],
            **doc,
            "content_hash": self._digest(row),
            "published_at": _iso(row[17]),
            "published_by": str(row[18]) if row[18] else None,
            "validation": (
                {"valid": not any(i["severity"] == "ERROR" for i in issues), "issues": issues[:MAX_ISSUES]}
                if issues is not None
                else None
            ),
            "created_at": _iso(row[19]),
            "updated_at": _iso(row[20]),
            "revision": int(row[21]),
        }

    def _insert_revision(
        self,
        conn: "psycopg.Connection[TupleRow]",
        caller: Caller,
        contract_id: UUID,
        revision_id: UUID,
        number: int,
        draft: dict[str, Any],
    ) -> None:
        self._require_references(conn, caller.tenant_id, draft)
        conn.execute(
            "INSERT INTO contract_revisions (tenant_id, id, contract_id, revision_no, state, input_schema,"
            " output_schema, business_assertions, budgets, default_mode, approval_policy,"
            " evaluation_requirements, step_graph, prompt_version_id, model_profile_id, policy_version_id,"
            " privacy_version_id) VALUES (%s,%s,%s,%s,'DRAFT',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                caller.tenant_id,
                revision_id,
                contract_id,
                number,
                *(Jsonb(draft[n]) for n in CONTENT_FIELDS[:4]),
                draft["default_mode"],
                *(Jsonb(draft[n]) for n in CONTENT_FIELDS[5:]),
                *(draft[f] for f, _ in REFERENCE_FIELDS),
            ),
        )
        self._add_capabilities(
            conn, caller.tenant_id, revision_id, {UUID(c) for c in draft["capability_ids"]}
        )

    @staticmethod
    def _add_capabilities(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, revision_id: UUID, capability_ids: set[UUID]
    ) -> None:
        for capability_id in sorted(capability_ids):
            conn.execute(
                "INSERT INTO contract_revision_capabilities (tenant_id, contract_revision_id, capability_id)"
                " VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (tenant, revision_id, capability_id),
            )

    def _require_references(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, draft: Mapping[str, Any]
    ) -> None:
        """References must exist in the tenant before an insert. Other findings are reported, not refused."""
        hard = [i for i in self._issues(conn, tenant, draft) if i["code"] in HARD_CODES]
        if hard:
            raise StoreError(
                "VALIDATION_FAILED",
                "The draft refers to something that does not exist.",
                field_errors=[
                    {"field": i["path"], "code": i["code"], "message": i["message"]} for i in hard[:20]
                ],
            )

    @staticmethod
    def _issues(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, doc: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Schema, reference, capability, DAG and assertion checks of a draft. Messages are fixed text."""
        issues: list[dict[str, Any]] = []

        def add(path: str, code: str, message: str, severity: str = "ERROR") -> None:
            issues.append({"path": path, "code": code, "severity": severity, "message": message})

        for name in ("input_schema", "output_schema"):
            try:
                Draft202012Validator.check_schema(doc[name])
            except JsonSchemaError:
                add(name, "INVALID_SCHEMA", "The value is not a valid JSON Schema.")
        for field, table in REFERENCE_FIELDS:
            found = conn.execute(
                f"SELECT lifecycle FROM {table} WHERE tenant_id = %s AND id = %s",  # noqa: S608
                (tenant, doc[field]),
            ).fetchone()
            if found is None:
                add(field, "REFERENCE_NOT_FOUND", "The referenced version does not exist.")
            elif found[0] == "RETIRED":
                add(field, "REFERENCE_RETIRED", "The referenced version is retired.")
        capability_ids = [UUID(str(c)) for c in doc["capability_ids"]]
        keys: dict[UUID, str] = {}
        effects: dict[UUID, str] = {}
        if capability_ids:
            for cid, key, state, effect in conn.execute(
                "SELECT c.id, c.capability_key, r.lifecycle_state, c.effect_class FROM capabilities c"
                " JOIN connector_revisions r ON r.tenant_id = c.tenant_id AND r.id = c.connector_revision_id"
                " WHERE c.tenant_id = %s AND c.id = ANY(%s)",
                (tenant, capability_ids),
            ).fetchall():
                keys[cid] = key
                effects[cid] = effect
                if state not in USABLE_CAPABILITY_STATES:
                    add(
                        "capability_ids",
                        "CAPABILITY_NOT_VALIDATED",
                        "The capability's connector revision is not validated.",
                    )
            for _ in set(capability_ids) - set(keys):
                add("capability_ids", "CAPABILITY_NOT_FOUND", "A referenced capability does not exist.")
        known_keys = set(keys.values())
        for name, assertion in doc["business_assertions"].items():
            wanted = assertion.get("capability_key")
            if wanted is not None and wanted not in known_keys:
                add(
                    f"business_assertions.{name}.capability_key",
                    "UNKNOWN_CAPABILITY_KEY",
                    "The assertion names a capability that the contract does not use.",
                )
        steps = (doc["step_graph"] or {}).get("steps") or []
        step_keys = [s["step_key"] for s in steps]
        if len(set(step_keys)) != len(step_keys):
            add("step_graph.steps", "DUPLICATE_STEP_KEY", "Step keys must be unique.")
        by_key = {s["step_key"]: s for s in steps}
        for index, step in enumerate(steps):
            for dep in step["depends_on"]:
                if dep not in by_key:
                    add(
                        f"step_graph.steps[{index}].depends_on", "UNKNOWN_STEP", "A dependency names no step."
                    )
            for cap in step["capability_ids"]:
                if UUID(str(cap)) not in set(capability_ids):
                    add(
                        f"step_graph.steps[{index}].capability_ids",
                        "STEP_CAPABILITY_NOT_IN_CONTRACT",
                        "A step uses a capability the contract does not list.",
                    )
        if _has_cycle(by_key):
            add("step_graph.steps", "STEP_CYCLE", "The step dependencies contain a cycle.")
        graph = doc["step_graph"] or {}
        if is_deterministic(graph):
            mixed = mixed_mode_reason(graph, doc["approval_policy"])
            if mixed:
                add("step_graph.execution_mode", "DETERMINISTIC_PLAN_INVALID", f"{MIXED_MODE}: {mixed}"[:500])
            if any(effect != "READ" for effect in effects.values()):
                add(
                    "capability_ids",
                    "DETERMINISTIC_PLAN_INVALID",
                    f"{MIXED_MODE}: a deterministic contract lists a capability that is not READ.",
                )
            try:
                plan = parse_plan(graph)
            except PlanInvalid as exc:
                add("step_graph.deterministic", exc.code, str(exc)[:500])
            else:
                if plan.exact_fields:
                    row = conn.execute(
                        "SELECT lifecycle, classification_rules FROM privacy_versions"
                        " WHERE tenant_id = %s AND id = %s",
                        (tenant, doc["privacy_version_id"]),
                    ).fetchone()
                    if row is None or row[0] != "APPROVED":
                        missing = list(plan.exact_fields)
                    else:
                        missing = unapproved_exact_fields(plan.exact_fields, row[1])
                    if missing:
                        add(
                            "step_graph.deterministic.exact_fields",
                            "EXACT_FIELDS_NOT_APPROVED",
                            "Exact fields need an ALLOW rule in an approved privacy version: "
                            + ", ".join(missing[:10]),
                        )
                for role, key in plan.capability_keys.items():
                    if key not in known_keys:
                        add(
                            f"step_graph.deterministic.capabilities.{role}",
                            "UNKNOWN_CAPABILITY_KEY",
                            "The deterministic plan names a capability that the contract does not list.",
                        )
        return issues[:MAX_ISSUES]


def _has_cycle(steps: Mapping[str, Any]) -> bool:
    state: dict[str, int] = {}

    def visit(key: str) -> bool:
        if state.get(key) == 1:
            return True
        if state.get(key) == 2:
            return False
        state[key] = 1
        for dep in steps[key]["depends_on"]:
            if dep in steps and visit(dep):
                return True
        state[key] = 2
        return False

    return any(visit(k) for k in steps)


def _pointer(parent: str, key: str) -> str:
    return f"{parent}/{key.replace('~', '~0').replace('/', '~1')}"


def _diff(path: str, before: Any, after: Any, out: list[dict[str, Any]]) -> None:
    """Changes between two JSON values as JSON Pointer paths. Lists and scalars are compared as a whole."""
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            _diff(_pointer(path, key), before.get(key), after.get(key), out)
        return
    out.append({"path": path or "/", "before": before, "after": after})
