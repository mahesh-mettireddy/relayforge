"""Policy and privacy-policy versions: list and create (API-034..037, DATA-T14, DATA-T15).

A version is immutable. A change is a new row with the next `version_no` of the same name. The caller
names the
version it edited (`base_version_no`) and a stale base is a conflict, so two editors never overwrite each
other
(API-C-09 with an explicit field). The version is created APPROVED: the contract has no approval route for a
policy, and nothing is live until a contract revision binds the version, an evaluation covers it and an
independent approver activates it (TASK-37). Each new version registers its CURRENT dependency row, the
key the
activation vector and the approvals read (DATA-T21).
"""

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.domain.hashing import canonical_json
from relayforge.infrastructure.db.mutations import Caller, Done, Mutator, Outcome, StoreError, has_permission
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

Conn = "psycopg.Connection[TupleRow]"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def fingerprint(content: Mapping[str, Any]) -> bytes:
    """Over the content only, so the same rules under another version number have the same fingerprint."""
    return hashlib.sha256(b"relayforge.version.v1\x00" + canonical_json(dict(content))).digest()


def rules_diff(old: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> str:
    """A short, deterministic summary: the rule ids added, removed and changed."""
    before = {str(r.get("rule_id")): r for r in old}
    after = {str(r.get("rule_id")): r for r in new}
    groups = (
        ("added", sorted(set(after) - set(before))),
        ("removed", sorted(set(before) - set(after))),
        ("changed", sorted(k for k in set(before) & set(after) if before[k] != after[k])),
    )
    parts = [f"{label} {len(ids)}: {', '.join(ids[:10])}" for label, ids in groups if ids]
    return ("; ".join(parts) or "no change")[:2000]


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The version is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


def _next_version(conn: Any, table: str, tenant: UUID, name: str, base: int | None) -> int:
    """The version number a new row takes, after the base check. `table` is a constant of this module."""
    latest = conn.execute(
        f"SELECT version_no FROM {table} WHERE tenant_id = %s AND name = %s ORDER BY version_no DESC LIMIT 1",  # noqa: S608
        (tenant, name),
    ).fetchone()
    current = int(latest[0]) if latest else None
    if current is None and base is not None:
        raise _invalid(
            "base_version_no", "NO_SUCH_VERSION", "No version of this name exists to base the change on."
        )
    if current is not None and base != current:
        raise StoreError(
            "REVISION_CONFLICT",
            "The latest version changed. Read it again and name it as base_version_no.",
            details={"current_version_no": current},
        )
    return (current or 0) + 1


def _register(conn: Any, tenant: UUID, dep_type: str, version_id: UUID, version_no: int) -> None:
    conn.execute(
        "INSERT INTO dependency_versions (tenant_id, dep_type, dep_id, current_revision_no, state)"
        " VALUES (%s, %s, %s, %s, 'CURRENT')",
        (tenant, dep_type, version_id, version_no),
    )


def _page(
    connect: ConnectionProvider,
    caller: Caller,
    permission: str,
    sql: str,
    limit: int,
    after: tuple[datetime, UUID] | None,
) -> tuple[list[tuple[Any, ...]], tuple[datetime, UUID] | None]:
    """`sql` selects `created_at` as column 6 and `id` as column 0, from a table filtered by `tenant_id =
    %s`."""
    where = ""
    params: list[Any] = [caller.tenant_id]
    if after is not None:
        where = " AND (created_at, id) < (%s, %s)"
        params.extend(after)
    params.append(limit + 1)
    with connect() as conn, tenant_transaction(conn, caller.tenant_id):
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
        rows = conn.execute(sql + where + " ORDER BY created_at DESC, id DESC LIMIT %s", params).fetchall()
    page = rows[:limit]
    return page, ((page[-1][6], page[-1][0]) if len(rows) > limit else None)


POLICY_SELECT = (
    "SELECT id, name, version_no, fingerprint, author, lifecycle, created_at, rules, diff_from_version_no,"
    " diff_summary FROM policy_versions WHERE tenant_id = %s"
)
PRIVACY_SELECT = (
    "SELECT id, name, version_no, fingerprint, author, lifecycle, created_at, classification_rules,"
    " recognizer_config, destination_allowlist FROM privacy_versions WHERE tenant_id = %s"
)


def _as_list(value: Any) -> list[Any]:
    """Rows that were not written through the API may hold another JSON shape. The contract has lists."""
    return value if isinstance(value, list) else []


def _recognizer(value: Any) -> dict[str, Any]:
    doc = value if isinstance(value, dict) else {}
    return {
        "entities": _as_list(doc.get("entities")),
        "min_score": str(doc.get("min_score", "0")),
        "custom_recognizers": _as_list(doc.get("custom_recognizers")),
    }


def _policy(raw: tuple[Any, ...], diff: tuple[int, str] | None = None) -> dict[str, Any]:
    return {
        "id": str(raw[0]),
        "name": raw[1],
        "version_no": int(raw[2]),
        "fingerprint": bytes(raw[3]).hex(),
        "author": str(raw[4]),
        "lifecycle": raw[5],
        "rules": _as_list(raw[7]),
        "diff_from_version_no": diff[0] if diff else raw[8],
        "diff_summary": diff[1] if diff else raw[9],
        "created_at": _iso(raw[6]),
    }


def _privacy(raw: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(raw[0]),
        "name": raw[1],
        "version_no": int(raw[2]),
        "fingerprint": bytes(raw[3]).hex(),
        "author": str(raw[4]),
        "lifecycle": raw[5],
        "classification_rules": _as_list(raw[7]),
        "recognizer_config": _recognizer(raw[8]),
        "destination_allowlist": _as_list(raw[9]),
        "created_at": _iso(raw[6]),
    }


class PolicyStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_policies(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None, diff_from: int | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        rows, nxt = _page(self._connect, caller, "policy:read", POLICY_SELECT, limit, after)
        older: dict[str, Any] = {}
        if (
            diff_from is not None and rows
        ):  # the diff of each listed version against version `diff_from` of its name
            with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
                found = conn.execute(
                    "SELECT name, rules FROM policy_versions WHERE tenant_id = %s AND version_no = %s"
                    " AND name = ANY(%s)",
                    (caller.tenant_id, diff_from, sorted({r[1] for r in rows})),
                ).fetchall()
                older = {r[0]: r[1] for r in found}
        items = [
            _policy(
                raw, (diff_from, rules_diff(older[raw[1]], raw[7])) if diff_from and raw[1] in older else None
            )
            for raw in rows
        ]
        return items, nxt

    def create_policy(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        name, base, rules = body["name"], body.get("base_version_no"), body["rules"]

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            ids = [r["rule_id"] for r in rules]
            if len(set(ids)) != len(ids):
                raise _invalid("rules", "DUPLICATE_RULE_ID", "Rule ids must be unique within a policy.")
            named = sorted({str(c) for r in rules for c in r.get("capabilities", [])})
            if named:
                found = conn.execute(
                    "SELECT count(*) FROM capabilities WHERE tenant_id = %s AND id = ANY(%s::uuid[])",
                    (tenant, named),
                ).fetchone()
                if found is None or int(found[0]) != len(named):
                    raise _invalid(
                        "rules",
                        "UNKNOWN_CAPABILITY",
                        "A rule names a capability that is not in the workspace.",
                    )
            version_no = _next_version(conn, "policy_versions", tenant, name, base)
            old = (
                conn.execute(
                    "SELECT rules FROM policy_versions WHERE tenant_id = %s AND name = %s AND version_no = %s",
                    (tenant, name, base),
                ).fetchone()
                if base is not None
                else None
            )
            summary = rules_diff(old[0], rules) if old else None
            version_id, digest = uuid4(), fingerprint({"rules": rules})
            try:
                with conn.transaction():  # a concurrent creator of the same version loses on the unique key
                    conn.execute(
                        "INSERT INTO policy_versions (tenant_id, id, name, version_no, fingerprint, author, lifecycle,"
                        " rules, diff_from_version_no, diff_summary) VALUES (%s,%s,%s,%s,%s,%s,'APPROVED',%s,%s,%s)",
                        (
                            tenant,
                            version_id,
                            name,
                            version_no,
                            digest,
                            caller.principal_id,
                            Jsonb(rules),
                            base,
                            summary,
                        ),
                    )
            except pgerr.UniqueViolation as exc:
                raise StoreError("REVISION_CONFLICT", "The latest version changed. Read it again.") from exc
            _register(conn, tenant, "POLICY", version_id, version_no)
            raw = conn.execute(POLICY_SELECT + " AND id = %s", (tenant, version_id)).fetchone()
            assert raw is not None  # noqa: S101
            return Done(
                201,
                _policy(raw),
                "policy",
                version_id,
                {
                    "name": name,
                    "version_no": version_no,
                    "fingerprint": digest.hex(),
                    "diff_from_version_no": base,
                    "diff_summary": summary,
                },
            )

        return self._mutations.run(
            caller,
            permission="policy:write",
            event="policy.created",
            operation="POST /v1/policies",
            key=key,
            request=body,
            work=work,
        )


class PrivacyStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_privacy(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        rows, nxt = _page(self._connect, caller, "privacy:read", PRIVACY_SELECT, limit, after)
        return [_privacy(r) for r in rows], nxt

    def create_privacy(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        name, base = body["name"], body.get("base_version_no")
        content = {k: body[k] for k in ("classification_rules", "recognizer_config", "destination_allowlist")}

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            ids = [r["rule_id"] for r in content["classification_rules"]]
            if len(set(ids)) != len(ids):
                raise _invalid("classification_rules", "DUPLICATE_RULE_ID", "Rule ids must be unique.")
            targets = [d["destination"] for d in content["destination_allowlist"]]
            if len(set(targets)) != len(targets):
                raise _invalid(
                    "destination_allowlist", "DUPLICATE_DESTINATION", "Destinations must be unique."
                )
            version_no = _next_version(conn, "privacy_versions", tenant, name, base)
            version_id, digest = uuid4(), fingerprint(content)
            try:
                with conn.transaction():
                    conn.execute(
                        "INSERT INTO privacy_versions (tenant_id, id, name, version_no, fingerprint, author, lifecycle,"
                        " classification_rules, recognizer_config, destination_allowlist)"
                        " VALUES (%s,%s,%s,%s,%s,%s,'APPROVED',%s,%s,%s)",
                        (
                            tenant,
                            version_id,
                            name,
                            version_no,
                            digest,
                            caller.principal_id,
                            Jsonb(content["classification_rules"]),
                            Jsonb(content["recognizer_config"]),
                            Jsonb(content["destination_allowlist"]),
                        ),
                    )
            except pgerr.UniqueViolation as exc:
                raise StoreError("REVISION_CONFLICT", "The latest version changed. Read it again.") from exc
            _register(conn, tenant, "PRIVACY", version_id, version_no)
            raw = conn.execute(PRIVACY_SELECT + " AND id = %s", (tenant, version_id)).fetchone()
            assert raw is not None  # noqa: S101
            return Done(
                201,
                _privacy(raw),
                "privacy_policy",
                version_id,
                {
                    "name": name,
                    "version_no": version_no,
                    "fingerprint": digest.hex(),
                    "base_version_no": base,
                },
            )

        return self._mutations.run(
            caller,
            permission="privacy:write",
            event="privacy_policy.created",
            operation="POST /v1/privacy-policies",
            key=key,
            request=body,
            work=work,
        )
