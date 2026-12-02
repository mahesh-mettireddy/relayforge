"""Which tenants the activation sweep visits (TASK-37).

`RELAYFORGE_ACTIVATION_SWEEP_TENANTS` (comma separated tenant ids) names them explicitly. Without it the
lister
asks the database as `rf_worker`. Row level security gives that role no cross-tenant read of `activations`, so
until the owner of the schema adds a discovery policy (see docs/interface-requests/governed-wiring.md) the
database answer is empty and the activity logs a warning each tick instead of failing.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

from relayforge.infrastructure.db.dsn import ConfigError

SWEEP_TENANTS_ENV = "RELAYFORGE_ACTIVATION_SWEEP_TENANTS"


def configured_tenants(raw: str | None) -> list[UUID] | None:
    if raw is None or not raw.strip():
        return None
    try:
        return sorted({UUID(part.strip()) for part in raw.split(",") if part.strip()}, key=str)
    except ValueError as exc:
        raise ConfigError(f"{SWEEP_TENANTS_ENV} must be a comma separated list of tenant ids") from exc


def tenant_lister(connect: Callable[[], AbstractContextManager[Any]]) -> Callable[[], list[UUID]]:
    explicit = configured_tenants(os.environ.get(SWEEP_TENANTS_ENV))

    def list_tenants() -> list[UUID]:
        if explicit is not None:
            return list(explicit)
        with connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT tenant_id FROM activations WHERE status IN ('ACTIVE','STALE')"
            ).fetchall()
        return [r[0] for r in rows]

    return list_tenants
