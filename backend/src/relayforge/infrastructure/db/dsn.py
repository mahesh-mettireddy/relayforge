"""Service DSNs from deployment configuration. Passwords come from mounted secret files, never from literals.

A missing setting fails explicitly (no defaults that hide a misconfiguration).
"""

import os
from pathlib import Path

from psycopg import conninfo


class ConfigError(RuntimeError):
    """A required deployment setting is missing."""


def require_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise ConfigError(f"required environment variable {name} is not set")
    return value


def service_dsn(role: str, secret_name: str) -> str:
    """Build the DSN of a service role. Needs RELAYFORGE_PG_HOST and RELAYFORGE_PG_DATABASE.

    The password is read from RELAYFORGE_SECRETS_DIR/<secret_name> (default /run/secrets).
    """
    secrets_dir = Path(os.environ.get("RELAYFORGE_SECRETS_DIR") or "/run/secrets")
    password_file = secrets_dir / secret_name
    try:
        password = password_file.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"cannot read the {secret_name} secret file") from exc
    return conninfo.make_conninfo(
        host=require_env("RELAYFORGE_PG_HOST"),
        port=os.environ.get("RELAYFORGE_PG_PORT") or "5432",
        dbname=require_env("RELAYFORGE_PG_DATABASE"),
        user=role,
        password=password,
    )


def assert_least_privilege_role(dsn: str, expected_role: str) -> None:
    """Stop the process unless it is connected as its own service role and that role is unprivileged.

    A deployment mistake (the admin DSN in a service, a superuser, a role with BYPASSRLS) would bypass
    row level security for every query of the process. The message names the role, never a password.
    """
    import psycopg

    with psycopg.connect(dsn, connect_timeout=10) as conn:
        row = conn.execute(
            "SELECT current_user, r.rolsuper, r.rolbypassrls FROM pg_roles r "
            "WHERE r.rolname = current_user"
        ).fetchone()
        conn.rollback()
    if row is None:
        raise ConfigError("the connected database role cannot be identified")
    user, superuser, bypass = row
    if user != expected_role:
        raise ConfigError(f"connected as database role {user}, expected {expected_role}")
    if superuser or bypass:
        raise ConfigError(f"database role {user} must not be a superuser or have BYPASSRLS")
