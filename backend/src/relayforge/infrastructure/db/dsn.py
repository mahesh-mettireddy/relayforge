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
