"""Workflow ID derivation shared by the API (writer) and the relay (reader). Imports no Temporal code."""

import uuid


def run_workflow_id(tenant_id: uuid.UUID, run_id: uuid.UUID) -> str:
    """OBX-03: derived from tenant and run only, canonical lowercase hyphenated UUIDs."""
    return f"rf-run-{tenant_id}-{run_id}"
