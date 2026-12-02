"""Model token reservation for the planner (DSP-13, RF-B01). Runs as rf_worker.

Uses the run budget ledger in `run_db` unchanged: the reservation is keyed `(tenant, run, key, TOKENS)`, so a
retried planner activity reserves once, and `run.complete_plan` settles the same key from the model call row.
"""

import asyncio
import uuid

import psycopg

from relayforge.application.context import Reservation
from relayforge.domain.errors import StateConflict
from relayforge.domain.ids import TenantContext
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.activities import run_db

TOKENS = "TOKENS"


class PgModelBudget:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    async def reserve_tokens(
        self, ctx: TenantContext, run_id: uuid.UUID, key: str, amount: int
    ) -> Reservation:
        def work() -> Reservation:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, ctx.tenant_id):
                try:
                    ok = run_db.reserve_budget(conn, ctx.tenant_id, run_id, TOKENS, amount, key)
                except StateConflict:
                    return Reservation.CHANGED
                return Reservation.RESERVED if ok else Reservation.REFUSED

        return await asyncio.to_thread(work)

    async def settle_tokens(
        self, ctx: TenantContext, run_id: uuid.UUID, key: str, actual: int | None
    ) -> None:
        def work() -> None:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, ctx.tenant_id):
                run_db.settle_budget(
                    conn, ctx.tenant_id, run_id, TOKENS, key, actual or 0, unknown=actual is None
                )

        await asyncio.to_thread(work)
