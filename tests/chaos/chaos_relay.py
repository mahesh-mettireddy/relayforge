"""A real outbox relay process for the chaos suite that dies with SIGKILL right after Temporal accepted a start and
before the outbox row is acknowledged (OBX-07 b). Test code only.

Environment: RF_CHAOS_TEMPORAL (host:port), RF_CHAOS_RELAY_DSN (rf_relay DSN), RF_CHAOS_QUEUE (task queue).
"""
import asyncio
import os
import signal
from collections.abc import Mapping
from typing import Any

import psycopg
from temporalio.client import Client

from relayforge.infrastructure.outbox.gateway import SendOutcome, TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig


class KilledAfterSend:
    def __init__(self, inner: TemporalGateway) -> None:
        self.inner = inner

    async def start(self, workflow_id: str, workflow_type: str, argument: Mapping[str, Any],
                    task_queue: str) -> SendOutcome:
        await self.inner.start(workflow_id, workflow_type, argument, task_queue)
        os.kill(os.getpid(), signal.SIGKILL)
        raise AssertionError("unreachable")

    async def signal(self, workflow_id: str, signal_name: str, argument: Mapping[str, Any]) -> SendOutcome:
        await self.inner.signal(workflow_id, signal_name, argument)
        os.kill(os.getpid(), signal.SIGKILL)
        raise AssertionError("unreachable")


async def main() -> None:
    client = await Client.connect(os.environ["RF_CHAOS_TEMPORAL"])
    cfg = RelayConfig(owner=f"relay-killed-{os.getpid()}", task_queue=os.environ["RF_CHAOS_QUEUE"], batch_size=50,
                      lease_seconds=2.0, alert_attempts=3)
    with psycopg.connect(os.environ["RF_CHAOS_RELAY_DSN"]) as conn:
        await OutboxRelay(KilledAfterSend(TemporalGateway(client)), cfg).run_once(conn)


asyncio.run(main())
