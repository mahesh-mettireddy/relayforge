"""Workflow service port of the relay and its Temporal adapter (OBX-04, OBX-05).

Start uses workflow ID reuse policy REJECT_DUPLICATE and conflict policy USE_EXISTING (SPK-02). A start that
finds a running execution returns it. A start rejected because a closed execution holds the ID is reported as
CLOSED and never restarts the run (D-A18). A signal to an absent or closed workflow is reported as ABSENT.
"""

import enum
from collections.abc import Mapping
from typing import Any, Protocol

from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode


class SendOutcome(enum.Enum):
    SENT = "SENT"  # accepted, or the existing running execution was returned
    CLOSED = "CLOSED"  # start rejected: a closed execution holds this workflow ID
    ABSENT = "ABSENT"  # signal target does not exist or is closed


class WorkflowGateway(Protocol):
    async def start(
        self, workflow_id: str, workflow_type: str, argument: Mapping[str, Any], task_queue: str
    ) -> SendOutcome: ...

    async def signal(
        self, workflow_id: str, signal_name: str, argument: Mapping[str, Any]
    ) -> SendOutcome: ...


class TemporalGateway:
    def __init__(self, client: Client) -> None:
        self._client = client

    async def start(
        self, workflow_id: str, workflow_type: str, argument: Mapping[str, Any], task_queue: str
    ) -> SendOutcome:
        try:
            await self._client.start_workflow(
                workflow_type,
                dict(argument),
                id=workflow_id,
                task_queue=task_queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
            )
        except WorkflowAlreadyStartedError:
            return SendOutcome.CLOSED
        return SendOutcome.SENT

    async def signal(self, workflow_id: str, signal_name: str, argument: Mapping[str, Any]) -> SendOutcome:
        handle = self._client.get_workflow_handle(workflow_id)
        try:
            await handle.signal(signal_name, dict(argument))
        except RPCError as exc:
            if exc.status == RPCStatusCode.NOT_FOUND:
                return SendOutcome.ABSENT
            raise
        return SendOutcome.SENT
