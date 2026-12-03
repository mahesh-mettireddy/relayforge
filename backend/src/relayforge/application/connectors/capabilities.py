"""Registration of READ capabilities for an exact connector revision.

A connector revision declares what it offers in `config.capability` (key, adapter_id, destination,
data_classification, resource_resolver). This service binds one READ capability to the exact revision, with
the descriptor derived from the stored manifest and nothing else. The stored capability is the subject of
the validation (the validation target refuses a revision without it), so it is registered while the
revision is REGISTERED. A contract can use it only once the revision is VALIDATED or SHADOW_READY
(ContractStore). The service never registers a WRITE capability, never touches a revision that is not the
latest of its connector, and registers the same revision once: a rerun, in any later state, returns the
stored capability. A new row is written only while the revision is REGISTERED.

`CapabilityRepository` is implemented in `infrastructure/db/capability_store.py`. It runs the check and the
insert in one transaction with the revision row locked, so a newer revision or a revocation cannot slip in
between.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

REGISTRABLE_STATES = ("REGISTERED", "VALIDATING", "VALIDATED", "SHADOW_READY")
NEW_ROW_STATE = "REGISTERED"  # a later state only returns the capability that exists
CLASSIFICATIONS = ("PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED")
CAPABILITY_VERSION = 1
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,199}$")
_DECLARED = ("key", "adapter_id", "destination", "data_classification", "resource_resolver")
_TEXT = re.compile(r"^[^\x00-\x1f\x7f]{1,255}$")


class CapabilityRefused(Exception):
    """The capability cannot be registered. `code` is stable and safe to print."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RevisionView:
    """What the repository reads under the row lock."""

    revision_id: UUID
    connector_id: UUID
    protocol: str
    lifecycle_state: str
    is_latest: bool
    manifest: Mapping[str, Any]


@dataclass(frozen=True)
class Descriptor:
    key: str
    version: int
    document: dict[str, Any]
    digest: bytes


@dataclass(frozen=True)
class RegisteredCapability:
    capability_id: UUID
    connector_revision_id: UUID
    capability_key: str
    created: bool


class CapabilityRepository(Protocol):
    def register_read(
        self, tenant_id: UUID, revision_id: UUID, actor_principal_id: UUID, derive: Any
    ) -> RegisteredCapability:
        """Lock the revision, call `derive(RevisionView) -> Descriptor` and insert it (or return the stored
        row of the same revision, key and descriptor). Raises CapabilityRefused."""
        ...


def derive_descriptor(view: RevisionView) -> Descriptor:
    """The READ descriptor of one revision. Pure: raises CapabilityRefused for anything that is not a
    registered or validated, latest revision with a well-formed declaration."""
    if view.lifecycle_state not in REGISTRABLE_STATES:
        raise CapabilityRefused(
            "REVISION_NOT_REGISTRABLE", f"the revision is {view.lifecycle_state}, not REGISTERED or validated"
        )
    if not view.is_latest:
        raise CapabilityRefused("REVISION_NOT_LATEST", "a newer revision of the connector exists")
    declared = view.manifest.get("capability")
    if not isinstance(declared, Mapping):
        raise CapabilityRefused("CAPABILITY_NOT_DECLARED", "the manifest declares no config.capability")
    unknown = set(declared) - set(_DECLARED)
    if unknown:
        raise CapabilityRefused(
            "CAPABILITY_DECLARATION_INVALID", "unknown fields: " + ", ".join(sorted(unknown))
        )
    key = declared.get("key")
    if not isinstance(key, str) or not _KEY.match(key):
        raise CapabilityRefused("CAPABILITY_DECLARATION_INVALID", "key is missing or malformed")
    for field in ("adapter_id", "destination"):
        value = declared.get(field)
        if not isinstance(value, str) or not _TEXT.match(value):
            raise CapabilityRefused("CAPABILITY_DECLARATION_INVALID", f"{field} is missing or malformed")
    classification = str(declared.get("data_classification", "")).upper()
    if classification not in CLASSIFICATIONS:
        raise CapabilityRefused("CAPABILITY_DECLARATION_INVALID", "data_classification is not a known class")
    resolver = declared.get("resource_resolver")
    if resolver is not None and (not isinstance(resolver, str) or not _TEXT.match(resolver)):
        raise CapabilityRefused("CAPABILITY_DECLARATION_INVALID", "resource_resolver is malformed")
    document: dict[str, Any] = {
        **{k: declared[k] for k in _DECLARED if k in declared},
        "protocol": view.protocol,
        "input_schema": _input_schema(view.manifest),
        "output_schema": _output_schema(view.manifest),
    }
    digest = hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).digest()
    return Descriptor(key, CAPABILITY_VERSION, document, digest)


def _input_schema(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Parameters of the declared queries, when the manifest names them. Otherwise any object."""
    params: dict[str, Any] = {}
    for query in manifest.get("queries") or []:
        if isinstance(query, Mapping) and isinstance(query.get("params"), Mapping):
            params.update({str(k): {"type": "string"} for k in query["params"]})
    schema: dict[str, Any] = {"type": "object"}
    if params:
        schema.update({"properties": params, "additionalProperties": False})
    return schema


def _output_schema(manifest: Mapping[str, Any]) -> dict[str, Any]:
    validation = manifest.get("validation")
    fields = validation.get("expected_fields") if isinstance(validation, Mapping) else None
    if isinstance(fields, list) and fields and all(isinstance(f, str) for f in fields):
        return {
            "type": "array",
            "items": {"type": "object", "required": list(fields), "properties": {f: {} for f in fields}},
        }
    return {"type": "array", "items": {"type": "object"}}


class CapabilityService:
    def __init__(self, repository: CapabilityRepository) -> None:
        self._repository = repository

    def register_read(
        self, tenant_id: UUID, revision_id: UUID, actor_principal_id: UUID
    ) -> RegisteredCapability:
        return self._repository.register_read(tenant_id, revision_id, actor_principal_id, derive_descriptor)
