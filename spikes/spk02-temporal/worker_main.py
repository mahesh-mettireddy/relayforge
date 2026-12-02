"""Worker process used by the kill and resume test. Usage: python worker_main.py <host:port>."""

import asyncio
import sys

from temporalio.client import Client
from temporalio.worker import Worker

from workflows import (
    TASK_QUEUE,
    ApprovalWorkflow,
    SweepWorkflow,
    dispatch_action,
    prepare_action,
)


async def main(target: str) -> None:
    client = await Client.connect(target)
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ApprovalWorkflow, SweepWorkflow],
        activities=[prepare_action, dispatch_action],
    )
    print("worker-ready", flush=True)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
