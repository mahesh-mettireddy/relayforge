"""Canonical serialization and hashes (DATA-HSH-01..04). Pure stdlib, no framework imports."""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID

HASH_VERSION = 1
_PREFIX = b"relayforge.hash.v1"
_MAX_SAFE_INT = 2**53 - 1
DOMAINS = frozenset({"action", "depvec", "activation", "request"})


class CanonicalizationError(ValueError):
    """Input that has no canonical form (floats, duplicate keys, naive datetimes, ...)."""


@dataclass(frozen=True)
class SetArray:
    """An array the schema declares as a set. Items are sorted by canonical serialization."""

    items: Sequence[object]


def canonical_decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise CanonicalizationError("non-finite decimal")
    if value.is_zero():
        return "0"
    return format(value.normalize(), "f")


def canonical_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise CanonicalizationError("naive datetime")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _string(value: str) -> str:
    out = unicodedata.normalize("NFC", value)
    out.encode("utf-8")  # rejects lone surrogates
    return out


def _quote(value: str) -> str:
    parts = ['"']
    for ch in _string(value):
        cp = ord(ch)
        if ch == '"':
            parts.append('\\"')
        elif ch == "\\":
            parts.append("\\\\")
        elif cp < 0x20:
            parts.append(f"\\u{cp:04x}")
        else:
            parts.append(ch)
    parts.append('"')
    return "".join(parts)


def _encode(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Enum):
        return _encode(value.value)
    if isinstance(value, int):
        if abs(value) > _MAX_SAFE_INT:
            raise CanonicalizationError("integer outside +/-(2^53-1) must be a decimal string")
        return str(value)
    if isinstance(value, float):
        raise CanonicalizationError("floats are rejected in hashed documents")
    if isinstance(value, Decimal):
        return _quote(canonical_decimal(value))
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, UUID):
        return _quote(str(value))
    if isinstance(value, datetime):
        return _quote(canonical_timestamp(value))
    if isinstance(value, SetArray):
        return "[" + ",".join(sorted(_encode(v) for v in value.items)) + "]"
    if isinstance(value, Mapping):
        items: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalizationError("object keys must be strings")
            nkey = _string(key)
            if nkey in items:
                raise CanonicalizationError("duplicate key after NFC normalization")
            items[nkey] = item
        return "{" + ",".join(f"{_quote(k)}:{_encode(items[k])}" for k in sorted(items)) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_encode(v) for v in value) + "]"
    raise CanonicalizationError(f"unsupported type {type(value).__name__}")


def canonical_json(value: object) -> bytes:
    return _encode(value).encode("utf-8")


def domain_hash(domain: str, document: object) -> bytes:
    """SHA-256 over `relayforge.hash.v1 0x00 <domain> 0x00 <canonical json>`."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown hash domain {domain!r}")
    header = _PREFIX + b"\x00" + domain.encode("ascii") + b"\x00"
    return hashlib.sha256(header + canonical_json(document)).digest()


@dataclass(frozen=True)
class BoundResource:
    entity_id: UUID
    revision_no: int


@dataclass(frozen=True)
class ActionHashDocument:
    """Material fields of DATA-HSH-01. Model text, timestamps, action id and approval data are excluded."""

    tenant_id: UUID
    run_id: UUID
    capability_id: UUID
    capability_version: int
    connector_revision_id: UUID
    connector_config_hash: str
    adapter_fingerprint: str
    contract_revision_id: UUID
    mode: str
    effect_class: str
    risk_class: str
    destination: str
    resource_key: str
    expected_resource_revision: str | None
    bound_resources: Sequence[BoundResource]
    arguments: Mapping[str, object]
    hash_version: int = HASH_VERSION

    def to_document(self) -> dict[str, object]:
        doc: dict[str, object] = {
            "hash_version": self.hash_version,
            "tenant_id": self.tenant_id,
            "run_id": self.run_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "connector_revision_id": self.connector_revision_id,
            "connector_config_hash": self.connector_config_hash,
            "adapter_fingerprint": self.adapter_fingerprint,
            "contract_revision_id": self.contract_revision_id,
            "mode": self.mode,
            "effect_class": self.effect_class,
            "risk_class": self.risk_class,
            "destination": self.destination,
            "resource_key": self.resource_key,
            "bound_resources": [
                {"entity_id": b.entity_id, "revision_no": b.revision_no}
                for b in sorted(self.bound_resources, key=lambda b: str(b.entity_id))
            ],
            "arguments": self.arguments,
        }
        if self.expected_resource_revision is not None:  # absent optional fields are omitted
            doc["expected_resource_revision"] = self.expected_resource_revision
        return doc


def action_hash(doc: ActionHashDocument) -> bytes:
    return domain_hash("action", doc.to_document())


@dataclass(frozen=True)
class DependencyEntry:
    dep_type: str
    dep_id: str
    revision_no: int


def dependency_vector_hash(entries: Sequence[DependencyEntry], revocation_epoch: int) -> bytes:
    ordered = sorted(entries, key=lambda e: (e.dep_type, e.dep_id))
    return domain_hash(
        "depvec",
        {
            "hash_version": HASH_VERSION,
            "entries": [
                {"dep_type": e.dep_type, "dep_id": e.dep_id, "revision_no": e.revision_no} for e in ordered
            ],
            "revocation_epoch": revocation_epoch,
        },
    )


def activation_manifest_hash(manifest: Mapping[str, object]) -> bytes:
    return domain_hash("activation", {"hash_version": HASH_VERSION, **manifest})


def request_hash(method: str, route_template: str, body: object, precondition: str | None) -> bytes:
    doc: dict[str, object] = {"method": method.upper(), "route": route_template, "body": body}
    if precondition is not None:
        doc["precondition"] = precondition
    return domain_hash("request", doc)
