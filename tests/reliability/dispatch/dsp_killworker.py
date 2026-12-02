"""A real worker process for the kill tests (TASK-39). It runs one dispatch and is killed with SIGKILL at a named
boundary, so no handler, finally block or context manager runs. Test code only.

Environment: RF_CHAOS_DSN (rf_worker DSN), RF_CHAOS (JSON job), RF_CHAOS_KILL_AT (boundary name).
Exit codes: 0 finished, 3 refused by a typed error. Killed by SIGKILL otherwise.
"""
import asyncio
import json
import os
import signal
import sys
import uuid

from dsp_support import FixedPolicy, TicketAdapter

from relayforge.application.dispatch import ActionRef, DispatchExecutor
from relayforge.application.ports.types import ClaimExpectations
from relayforge.domain.errors import DomainError
from relayforge.worker.activities.dispatch_db import PgDispatchStore


async def main() -> int:
    job = json.loads(os.environ["RF_CHAOS"])
    kill_at = os.environ.get("RF_CHAOS_KILL_AT", "")

    async def boundary(name: str) -> None:
        if name == kill_at:
            os.kill(os.getpid(), signal.SIGKILL)

    adapter = TicketAdapter(job["base"], job["read"], job["write"])
    ex = DispatchExecutor(PgDispatchStore(os.environ["RF_CHAOS_DSN"]), adapter, FixedPolicy(),
                          worker_id=f"killed-{os.getpid()}", adapter_timeout=job["timeout"], claim_margin=job["margin"],
                          verifier=adapter, reconciler=adapter, boundary=boundary)
    ref = ActionRef(uuid.UUID(job["tenant"]), uuid.UUID(job["run"]), uuid.UUID(job["action"]))
    exp = ClaimExpectations(bytes.fromhex(job["hash"]), bytes.fromhex(job["dep"]), uuid.UUID(job["approval"]), 1)
    try:
        await ex.dispatch(ref, exp)
    except DomainError:
        return 3
    return 0


sys.exit(asyncio.run(main()))
