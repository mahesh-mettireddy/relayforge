"""Gateway request document (reasoning-worker `validateProposalRequest`).

Pure. The envelope content the gateway receives is exactly the sanitized sections and the allowed capability
set. Raw entity values, the dependency vector and provenance stay in PostgreSQL.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from relayforge.application.context.model import BuiltContext
from relayforge.domain.errors import DomainError


def gateway_request(
    built: BuiltContext,
    *,
    envelope_id: UUID,
    request_id: str,
    trace_id: str | None,
    deadline_ms: int,
) -> dict[str, Any]:
    if len(built.profile.fingerprint) != 32:
        raise DomainError("model profile fingerprint must be a SHA-256 digest")
    return {
        "request_id": request_id,
        "correlation": {
            "run_id": str(built.run_id),
            "step_id": str(built.step_id),
            "plan_revision": built.plan_revision_no,
            "trace_id": trace_id,
        },
        "schema_id": "relayforge.proposal",
        "schema_version": 1,
        "model_profile": {
            "profile_id": str(built.profile.profile_id),
            "fingerprint": built.profile.fingerprint.hex(),
        },
        "context": {
            "envelope_id": str(envelope_id),
            "envelope_hash": built.envelope_hash.hex(),
            "dependency_vector_hash": built.dependency_vector_hash.hex(),
            "destination_class": built.destination_class,
            "allowed_capabilities": [dict(c) for c in built.allowed_capabilities],
            "sections": [{"kind": s.kind, "untrusted": s.untrusted, "text": s.text} for s in built.sections],
        },
        "budget": {
            "max_input_tokens": built.working_input_limit,
            "max_output_tokens": built.max_output_tokens,
            "deadline_ms": deadline_ms,
        },
    }
