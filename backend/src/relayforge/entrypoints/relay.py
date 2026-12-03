"""Composition root of the relay process (D-A04). Binds concrete adapters to ports."""

import asyncio
import logging
import os
import signal
import socket
import sys
import uuid

import psycopg
from temporalio.client import Client

from relayforge.infrastructure.db.dsn import (
    ConfigError,
    assert_least_privilege_role,
    require_env,
    service_dsn,
)
from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig

log = logging.getLogger("relayforge.relay")


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name) or default)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    dsn = service_dsn("rf_relay", "pg_relay")
    task_queue = require_env("TEMPORAL_TASK_QUEUE")
    address = require_env("TEMPORAL_ADDRESS")
    assert_least_privilege_role(dsn, "rf_relay")
    client = await Client.connect(
        address, namespace=os.environ.get("TEMPORAL_NAMESPACE") or "default"
    )
    config = RelayConfig(
        owner=f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}",
        task_queue=task_queue,
        batch_size=int(os.environ.get("RELAYFORGE_RELAY_BATCH") or 20),
        lease_seconds=_float("RELAYFORGE_RELAY_LEASE_SECONDS", 60.0),
        alert_attempts=int(os.environ.get("RELAYFORGE_RELAY_ALERT_ATTEMPTS") or 10),
    )
    poll = _float("RELAYFORGE_RELAY_POLL_SECONDS", 1.0)
    relay = OutboxRelay(TemporalGateway(client), config)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    log.info("relay started as rf_relay, temporal %s, task queue %s", address, task_queue)
    with psycopg.connect(dsn) as conn:
        while not stop.is_set():
            stats = await relay.run_once(conn)
            if stats.claimed == 0:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll)
                except TimeoutError:
                    pass


def run() -> int:
    """Process entry: a configuration error names the setting, prints no value and exits 2."""
    try:
        asyncio.run(main())
    except ConfigError as exc:
        sys.stderr.write(f"configuration error: {exc}\n")
        return 2
    log.info("relay stopped")
    return 0


if __name__ == "__main__":
    sys.exit(run())
