"""Activation sweep activities (TASK-37). Run as rf_worker, one tenant transaction per sweep.

`activation.list_tenants` names the tenants that hold a live activation through an injected lister, and
`activation.sweep` runs `PgActivationStore.sweep` for one tenant. The store is synchronous psycopg, so
each call
runs in a thread and leaves the event loop free. Payloads are identifiers and counts, never row data.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from temporalio import activity

from relayforge.domain.ids import TenantContext, TenantId
from relayforge.worker.workflows.activation_sweep import (
    LIST_TENANTS_ACTIVITY,
    SWEEP_TENANT_ACTIVITY,
    ActivationSweepCounts,
    ActivationSweepTenant,
)

log = logging.getLogger(__name__)
TenantLister = Callable[[], Sequence[uuid.UUID]]


class ActivationSweepActivities:
    def __init__(self, store: Any, tenants: TenantLister) -> None:
        self._store = store
        self._tenants = tenants

    @activity.defn(name=LIST_TENANTS_ACTIVITY)
    async def list_tenants(self, limit: int) -> list[str]:
        found = await asyncio.to_thread(self._tenants)
        if not found:
            log.warning("activation sweep found no tenant with a live activation")
        return [str(t) for t in sorted(found, key=str)[: max(limit, 0)]]

    @activity.defn(name=SWEEP_TENANT_ACTIVITY)
    async def sweep(self, inp: ActivationSweepTenant) -> ActivationSweepCounts:
        ctx = TenantContext(TenantId(uuid.UUID(inp.tenant_id)), None, f"activation-sweep:{inp.tenant_id}")
        result = await asyncio.to_thread(self._store.sweep, ctx)
        return ActivationSweepCounts(
            inp.tenant_id, int(result.expired), int(result.stale), int(result.envelopes_invalidated)
        )


def activation_sweep_functions(a: ActivationSweepActivities) -> list[Callable[..., object]]:
    return [a.list_tenants, a.sweep]
