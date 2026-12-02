"""Server-side browser sessions (DATA-T05) and workspace resolution (DATA-RLS-05, API-C-03).

The cookie value is `<tenant_id>.<opaque token>`. The tenant part only routes the lookup to the right RLS
scope, because the row is unreadable without a tenant context. It is never trusted: the row must also match
the SHA-256 of the token. The database stores hashes only (session and CSRF token). Revocation,
expiry, idle timeout, principal, tenant and membership status are checked on every authentication (SEC-09).
"""
import hashlib
import hmac
import secrets
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.tenant_context import identity_transaction, tenant_transaction
from relayforge.infrastructure.identity.errors import (
    AuthExpired,
    AuthInvalid,
    AuthRequired,
    CsrfFailed,
    WorkspaceNotPermitted,
)

ConnectionProvider = Callable[[], AbstractContextManager["psycopg.Connection[TupleRow]"]]
Clock = Callable[[], datetime]
REVOKE_BY_HASH_SQL = (
    "UPDATE sessions SET revoked_at = %s WHERE tenant_id = %s AND token_hash = %s AND revoked_at IS NULL"
)
REVOKE_BY_PRINCIPAL = (
    "UPDATE sessions SET revoked_at = %s WHERE tenant_id = %s AND principal_id = %s AND revoked_at IS NULL"
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


@dataclass(frozen=True)
class Workspace:
    tenant_id: UUID
    principal_id: UUID
    slug: str
    display_name: str


@dataclass(frozen=True)
class IssuedSession:
    cookie_value: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True)
class AuthenticatedIdentity:
    tenant_id: UUID
    principal_id: UUID
    session_id: UUID | None  # None for bearer calls
    roles: tuple[str, ...]


class SessionService:
    def __init__(
        self,
        connect: ConnectionProvider,
        *,
        idle_seconds: int,
        absolute_seconds: int,
        clock: Clock = _utcnow,
    ) -> None:
        self._connect = connect
        self._idle = timedelta(seconds=idle_seconds)
        self._absolute = timedelta(seconds=absolute_seconds)
        self._clock = clock

    # workspace resolution
    def workspaces(self, issuer: str, subject: str) -> list[Workspace]:
        """Workspaces where this verified identity is an ACTIVE principal with an ACTIVE membership."""
        with self._connect() as conn, identity_transaction(conn, issuer, subject):
            rows = conn.execute(
                """SELECT t.id, p.id, t.slug, t.display_name
                     FROM principals p JOIN tenants t ON t.id = p.tenant_id
                    WHERE p.issuer = %s AND p.subject = %s AND p.status = 'ACTIVE' AND t.status = 'ACTIVE'
                      AND EXISTS (SELECT 1 FROM memberships m WHERE m.tenant_id = p.tenant_id
                                   AND m.principal_id = p.id AND m.status = 'ACTIVE')
                    ORDER BY t.slug""",
                (issuer, subject),
            ).fetchall()
        return [Workspace(r[0], r[1], r[2], r[3]) for r in rows]

    def select_workspace(self, issuer: str, subject: str, requested_slug: str | None) -> Workspace:
        """The workspace comes from memberships. A slug only selects among them. Others are denied."""
        available = self.workspaces(issuer, subject)
        chosen: Workspace | None = None
        if requested_slug is None:
            chosen = available[0] if len(available) == 1 else None
        else:
            chosen = next((w for w in available if w.slug == requested_slug), None)
        if chosen is None:
            self.audit("WORKSPACE_NOT_PERMITTED", issuer=issuer, subject=subject, workspace=requested_slug)
            raise WorkspaceNotPermitted()
        return chosen

    def audit(
        self, event_type: str, *, issuer: str | None = None, subject: str | None = None,
        workspace: str | None = None, reason: str | None = None, request_id: str | None = None,
    ) -> None:
        """Platform audit before a tenant is known (DATA-T60). Failure raises, so a denial is never silent."""
        with self._connect() as conn, conn.transaction():
            conn.execute(
                "INSERT INTO security_audit_events (id, event_type, actor_issuer, actor_subject,"
                " requested_workspace, reason_code, request_id, data) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (uuid.uuid4(), event_type, issuer, subject, (workspace or None) and workspace[:63], reason,
                 request_id, Jsonb({})),
            )

    # lifecycle
    def _insert(
        self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, principal_id: UUID
    ) -> IssuedSession:
        now = self._clock()
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = now + self._absolute
        conn.execute(
            "INSERT INTO sessions (tenant_id, id, principal_id, token_hash, csrf_binding_hash, expires_at,"
            " last_seen_at, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant_id, uuid.uuid4(), principal_id, _sha256(token), _sha256(csrf), expires, now, now),
        )
        return IssuedSession(f"{tenant_id}.{token}", csrf, expires)

    def create(self, workspace: Workspace) -> IssuedSession:
        with self._connect() as conn, tenant_transaction(conn, workspace.tenant_id):
            return self._insert(conn, workspace.tenant_id, workspace.principal_id)

    @staticmethod
    def _parse(cookie_value: str | None) -> tuple[UUID, str]:
        if not cookie_value:
            raise AuthRequired()
        tenant_part, _, token = cookie_value.partition(".")
        try:
            return UUID(tenant_part), token
        except ValueError as exc:
            raise AuthInvalid("The session is not valid.") from exc

    def _load(
        self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, token: str
    ) -> tuple[Any, ...] | None:
        return conn.execute(
            """SELECT s.id, s.principal_id, s.expires_at, s.revoked_at, s.last_seen_at, s.created_at,
                      s.csrf_binding_hash, p.status, t.status
                 FROM sessions s
                 JOIN principals p ON p.tenant_id = s.tenant_id AND p.id = s.principal_id
                 JOIN tenants t ON t.id = s.tenant_id
                WHERE s.tenant_id = %s AND s.token_hash = %s""",
            (tenant_id, _sha256(token)),
        ).fetchone()

    def authenticate(self, cookie_value: str | None) -> tuple[AuthenticatedIdentity, bytes]:
        """Returns the identity and the CSRF binding hash. Raises on an unusable session."""
        tenant_id, token = self._parse(cookie_value)
        now = self._clock()
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            row = self._load(conn, tenant_id, token)
            if row is None:
                raise AuthInvalid("The session is not valid.")
            sid, pid, expires_at, revoked_at, last_seen, created, csrf_hash, p_status, t_status = row
            if revoked_at is not None or p_status != "ACTIVE" or t_status != "ACTIVE":
                raise AuthInvalid("The session is not valid.")
            if now >= expires_at or now >= (last_seen or created) + self._idle:
                raise AuthExpired()
            roles = self._roles(conn, tenant_id, pid)
            if not roles:
                raise WorkspaceNotPermitted()
            conn.execute("UPDATE sessions SET last_seen_at = %s WHERE tenant_id = %s AND id = %s",
                         (now, tenant_id, sid))
        return AuthenticatedIdentity(tenant_id, pid, sid, roles), bytes(csrf_hash)

    @staticmethod
    def _roles(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, principal_id: UUID) -> tuple[str, ...]:
        rows = conn.execute(
            "SELECT role_key FROM memberships WHERE tenant_id = %s AND principal_id = %s"
            " AND status = 'ACTIVE' ORDER BY role_key",
            (tenant_id, principal_id),
        ).fetchall()
        return tuple(r[0] for r in rows)

    def identity_for_workspace(self, workspace: Workspace) -> AuthenticatedIdentity:
        """Bearer calls: a verified token plus a permitted workspace, rechecked against memberships."""
        with self._connect() as conn, tenant_transaction(conn, workspace.tenant_id):
            roles = self._roles(conn, workspace.tenant_id, workspace.principal_id)
        if not roles:
            raise WorkspaceNotPermitted()
        return AuthenticatedIdentity(workspace.tenant_id, workspace.principal_id, None, roles)

    def permissions(self, identity: AuthenticatedIdentity) -> tuple[str, ...]:
        now = self._clock()
        with self._connect() as conn, tenant_transaction(conn, identity.tenant_id):
            rows = conn.execute(
                "SELECT DISTINCT permission FROM grants WHERE tenant_id = %s AND principal_id = %s"
                " AND status = 'ACTIVE' AND (expires_at IS NULL OR expires_at > %s) ORDER BY permission",
                (identity.tenant_id, identity.principal_id, now),
            ).fetchall()
        return tuple(r[0] for r in rows)

    def principal_ref(self, identity: AuthenticatedIdentity) -> dict[str, Any]:
        """PrincipalRef of the caller (API-004): id, display name and kind."""
        with self._connect() as conn, tenant_transaction(conn, identity.tenant_id):
            row = conn.execute(
                "SELECT display_name, kind FROM principals WHERE tenant_id = %s AND id = %s",
                (identity.tenant_id, identity.principal_id),
            ).fetchone()
        if row is None:
            raise AuthInvalid("The session is not valid.")
        return {"id": str(identity.principal_id), "display_name": row[0], "kind": row[1]}

    def identity_key(self, identity: AuthenticatedIdentity) -> tuple[str, str]:
        """The verified (issuer, subject) of the caller's principal."""
        with self._connect() as conn, tenant_transaction(conn, identity.tenant_id):
            row = conn.execute(
                "SELECT issuer, subject FROM principals WHERE tenant_id = %s AND id = %s",
                (identity.tenant_id, identity.principal_id),
            ).fetchone()
        if row is None:
            raise AuthInvalid("The session is not valid.")
        return str(row[0]), str(row[1])

    def workspaces_of(self, identity: AuthenticatedIdentity) -> list[Workspace]:
        """The caller's memberships: workspaces with an ACTIVE principal, membership and tenant (API-005)."""
        issuer, subject = self.identity_key(identity)
        return self.workspaces(issuer, subject)

    def switch_workspace(
        self, cookie_value: str | None, identity: AuthenticatedIdentity, target: UUID, request_id: str
    ) -> tuple[IssuedSession, Workspace]:
        """API-006: revoke the current session and create one bound to `target`, in one transaction.

        The target needs an ACTIVE principal of the same verified identity, an ACTIVE membership and an ACTIVE
        tenant. A missing target and a foreign one are the same denial, recorded in security_audit_events.
        """
        _, token = self._parse(cookie_value)
        issuer, subject = self.identity_key(identity)
        with self._connect() as conn:
            with identity_transaction(conn, issuer, subject):
                row = conn.execute(
                    """SELECT p.id, t.slug, t.display_name
                         FROM principals p JOIN tenants t ON t.id = p.tenant_id
                        WHERE p.tenant_id = %s AND p.issuer = %s AND p.subject = %s AND p.status = 'ACTIVE'
                          AND t.status = 'ACTIVE'
                          AND EXISTS (SELECT 1 FROM memberships m WHERE m.tenant_id = p.tenant_id
                                       AND m.principal_id = p.id AND m.status = 'ACTIVE')""",
                    (target, issuer, subject),
                ).fetchone()
                if row is not None:
                    workspace = Workspace(target, row[0], row[1], row[2])
                    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(identity.tenant_id),))
                    revoked = conn.execute(
                        REVOKE_BY_HASH_SQL, (self._clock(), identity.tenant_id, _sha256(token))
                    ).rowcount
                    if revoked != 1:
                        raise AuthInvalid("The session is not valid.")
                    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(target),))
                    issued = self._insert(conn, target, workspace.principal_id)
                    conn.execute(
                        "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, actor_principal_id,"
                        " decision, rule_ids, request_id, data)"
                        " SELECT %s, %s, 'session.workspace_switched', p.kind, p.id, 'ALLOW', %s, %s, %s"
                        " FROM principals p WHERE p.tenant_id = %s AND p.id = %s",
                        (
                            target, uuid.uuid4(), ["identity:session"], request_id,
                            Jsonb({"from_workspace_id": str(identity.tenant_id)}), target,
                            workspace.principal_id,
                        ),
                    )
        if row is None:
            self.audit(
                "WORKSPACE_NOT_PERMITTED", issuer=issuer, subject=subject, workspace=str(target),
                reason="SESSION_SWITCH", request_id=request_id,
            )
            raise WorkspaceNotPermitted()
        return issued, workspace

    def rotate(self, cookie_value: str | None) -> IssuedSession:
        """Replace a session and revoke the old one in one transaction (fixation, privilege change)."""
        identity, _ = self.authenticate(cookie_value)
        _, token = self._parse(cookie_value)
        with self._connect() as conn, tenant_transaction(conn, identity.tenant_id):
            conn.execute(
                REVOKE_BY_HASH_SQL,
                (self._clock(), identity.tenant_id, _sha256(token)),
            )
            return self._insert(conn, identity.tenant_id, identity.principal_id)

    def revoke(self, cookie_value: str | None) -> bool:
        """Logout. Idempotent: an unknown or already revoked session returns False."""
        try:
            tenant_id, token = self._parse(cookie_value)
        except (AuthRequired, AuthInvalid):
            return False
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            cur = conn.execute(
                REVOKE_BY_HASH_SQL,
                (self._clock(), tenant_id, _sha256(token)),
            )
            return cur.rowcount == 1

    def revoke_all(self, tenant_id: UUID, principal_id: UUID) -> int:
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            cur = conn.execute(
                REVOKE_BY_PRINCIPAL,
                (self._clock(), tenant_id, principal_id),
            )
            return cur.rowcount

    @staticmethod
    def check_csrf(stored_hash: bytes, presented: str | None) -> None:
        if not presented or not hmac.compare_digest(_sha256(presented), stored_hash):
            raise CsrfFailed()
